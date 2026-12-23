import * as vscode from "vscode";

type Schemas = Record<string, Record<string, string>>;
interface Kernel {
  language: string;
  status: string;
  executeCode(
    code: string,
    token: vscode.CancellationToken,
  ): AsyncIterable<{ items: { mime: string; data: Uint8Array }[] }>;
  onDidChangeStatus: vscode.Event<string>;
}
interface Jupyter {
  kernels?: { getKernel(uri: vscode.Uri): Thenable<Kernel | undefined> };
}

// Fixed probe, with no interpolated document text, no imports into user globals,
// no getattr on arbitrary user objects and no LazyFrame schema resolution.
export const PROBE = `(lambda fn: (lambda b, modules, ns: b.print("FRAMESENSE_JSON=" + b.__import__("json").dumps({
    name: {key: b.str(dtype) for key, dtype in obj.schema.items()}
    for name, obj in b.list(ns.items())
    if b.type(name) is b.str and not name.startswith("_")
    and "polars" in modules and b.type(obj) is modules["polars"].DataFrame
})))(fn.__builtins__["__import__"]("builtins"), fn.__builtins__["__import__"]("sys").modules, fn.__globals__))(lambda:None)`;

export class Snapshots implements vscode.Disposable {
  private rows = new Map<
    vscode.NotebookDocument,
    { schemas: Schemas; watcher: vscode.Disposable }
  >();

  get(doc: vscode.NotebookDocument) {
    return this.rows.get(doc)?.schemas;
  }
  clear(doc: vscode.NotebookDocument) {
    this.rows.get(doc)?.watcher.dispose();
    this.rows.delete(doc);
  }
  dispose() {
    for (const doc of this.rows.keys()) this.clear(doc);
  }

  async refresh() {
    const doc = vscode.window.activeNotebookEditor?.notebook;
    if (!doc || !vscode.workspace.isTrusted)
      return vscode.window.showInformationMessage(
        "Open a trusted notebook first.",
      );
    if (
      !vscode.workspace
        .getConfiguration("framesense")
        .get("jupyter.liveInspection")
    ) {
      return vscode.window.showInformationMessage(
        "Enable FrameSense › Jupyter: Live Inspection in user settings first.",
      );
    }
    this.clear(doc);
    const ext = vscode.extensions.getExtension<Jupyter>("ms-toolsai.jupyter");
    const token = new vscode.CancellationTokenSource();
    const timer = setTimeout(() => token.cancel(), 10000);
    try {
      const kernel = await (await ext?.activate())?.kernels?.getKernel(doc.uri);
      if (!kernel || kernel.language !== "python" || kernel.status !== "idle") {
        throw Error(
          "An idle Python kernel with Jupyter kernel API access is required.",
        );
      }
      let stdout = "";
      const decoder = new TextDecoder();
      for await (const output of kernel.executeCode(PROBE, token.token)) {
        for (const item of output.items) {
          if (item.mime.endsWith("stdout"))
            stdout += decoder.decode(item.data, { stream: true });
        }
      }
      const match = stdout.match(/^FRAMESENSE_JSON=(.+)$/m);
      if (!match)
        throw Error("No snapshot returned. Check Jupyter kernel access.");
      const schemas: Schemas = JSON.parse(match[1]);
      const watcher = kernel.onDidChangeStatus((status) => {
        if (status !== "idle") this.clear(doc);
      });
      this.rows.set(doc, { schemas, watcher });
      vscode.window.setStatusBarMessage(
        "FrameSense refreshed " +
          Object.keys(schemas).length +
          " DataFrame schemas",
        4000,
      );
    } catch (err) {
      void vscode.window.showWarningMessage("FrameSense: " + String(err));
    } finally {
      clearTimeout(timer);
      token.dispose();
    }
  }
}
