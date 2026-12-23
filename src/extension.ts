import * as vscode from "vscode";
import { dirname } from "node:path";
import { Worker } from "./worker";
import { Snapshots } from "./kernel";

export function activate(context: vscode.ExtensionContext) {
  const log = vscode.window.createOutputChannel("FrameSense");
  const worker = new Worker(context, log);
  const snapshots = new Snapshots();
  context.subscriptions.push(
    log,
    worker,
    snapshots,
    vscode.commands.registerCommand("framesense.refresh", () =>
      snapshots.refresh(),
    ),
    vscode.workspace.onDidCloseNotebookDocument((doc) => snapshots.clear(doc)),
    vscode.workspace.onDidChangeConfiguration((e) => {
      if (e.affectsConfiguration("framesense")) {
        snapshots.dispose();
        worker.dispose();
      }
    }),
    vscode.languages.registerCompletionItemProvider(
      [
        { language: "python", scheme: "file" },
        { language: "python", scheme: "untitled" },
        { language: "python", scheme: "vscode-notebook-cell" },
      ],
      {
        async provideCompletionItems(doc, pos, token) {
          const cfg = vscode.workspace.getConfiguration("framesense");
          if (
            !vscode.workspace.isTrusted ||
            !cfg.get("staticTracing.enabled", true)
          )
            return;
          const book =
            doc.uri.scheme === "vscode-notebook-cell"
              ? vscode.workspace.notebookDocuments.find((b) =>
                  b.getCells().some((c) => c.document === doc),
                )
              : undefined;
          const uri = book?.uri ?? doc.uri;
          const folder =
            vscode.workspace.getWorkspaceFolder(uri) ??
            (uri.scheme === "untitled"
              ? vscode.workspace.workspaceFolders?.[0]
              : undefined);
          const base =
            uri.scheme === "untitled"
              ? folder?.uri.fsPath
              : dirname(uri.fsPath);
          const preceding: string[] = [];
          for (const cell of book?.getCells() ?? []) {
            if (cell.document === doc) break;
            if (cell.document.languageId === "python")
              preceding.push(cell.document.getText());
          }
          const source = doc.getText(
            new vscode.Range(0, 0, pos.line, pos.character),
          );
          const result = await worker.request(
            {
              source,
              cells: preceding,
              base,
              root: folder?.uri.fsPath ?? base,
              files: !!base && cfg.get("fileMetadata.enabled"),
              external: cfg.get("fileMetadata.allowExternalPaths"),
              live:
                book && cfg.get("jupyter.liveInspection")
                  ? snapshots.get(book)
                  : undefined,
            },
            token,
          );
          if (!result?.columns || token.isCancellationRequested) return;
          const prefix = result.prefix ?? "";
          const range = new vscode.Range(pos.translate(0, -prefix.length), pos);
          return result.columns.map(([name, type], i) => {
            const item = new vscode.CompletionItem(
              name,
              vscode.CompletionItemKind.Field,
            );
            const quote = result.quote || '"';
            const field = result.chart
              ? name.replace(/[.\[\]]/g, "\\$&")
              : name;
            const escaped = JSON.stringify(field)
              .slice(1, -1)
              .replace(/\\"/g, '"')
              .replaceAll(quote, "\\" + quote);
            item.insertText = result.quote ? escaped : quote + escaped + quote;
            item.detail = type ? "FrameSense · " + type : "FrameSense";
            item.range = range;
            item.sortText = "0" + String(i).padStart(7, "0");
            return item;
          });
        },
      },
      '"',
      "'",
    ),
  );
}
