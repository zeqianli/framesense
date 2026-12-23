import * as vscode from "vscode";
import { spawn, ChildProcessWithoutNullStreams } from "node:child_process";
import { createInterface } from "node:readline";
import { existsSync } from "node:fs";
import { join } from "node:path";
import { homedir } from "node:os";

export interface Result {
  id: number;
  columns?: [string, string][];
  prefix?: string;
  quote?: string;
  chart?: boolean;
}

export class Worker implements vscode.Disposable {
  private process?: ChildProcessWithoutNullStreams;
  private next = 0;
  private pending = new Map<number, (result?: Result) => void>();
  private logged = false;
  constructor(
    private ctx: vscode.ExtensionContext,
    private log: vscode.OutputChannel,
  ) {}

  private start() {
    const engine = this.ctx.asAbsolutePath("engine");
    let uv = vscode.workspace
      .getConfiguration("framesense")
      .get("uvPath", "uv");
    const local = join(
      homedir(),
      ".local",
      "bin",
      process.platform === "win32" ? "uv.exe" : "uv",
    );
    if (uv === "uv" && existsSync(local)) uv = local;
    const proc = spawn(
      uv,
      [
        "run",
        "--no-config",
        "--frozen",
        "--no-dev",
        "--python",
        "3.12",
        "python",
        "-I",
        "-u",
        "framesense.py",
      ],
      {
        cwd: engine,
        windowsHide: true,
        env: {
          ...process.env,
          UV_PROJECT_ENVIRONMENT: join(
            this.ctx.globalStorageUri.fsPath,
            "worker-0.1",
          ),
          UV_NO_ENV_FILE: "1",
          POLARS_MAX_THREADS: "2",
        },
      },
    );
    this.process = proc;
    createInterface({ input: proc.stdout }).on("line", (line) => {
      try {
        const result: Result = JSON.parse(line);
        this.pending.get(result.id)?.(result);
      } catch {
        this.log.appendLine("Unexpected response from worker");
      }
    });
    proc.stderr.on("data", (data) => this.log.append(data.toString()));
    const fail = (reason: string) => {
      if (proc !== this.process) return;
      this.log.appendLine(reason);
      this.dispose();
      if (!this.logged) {
        this.logged = true;
        void vscode.window.showWarningMessage(
          "FrameSense worker stopped. Check uv and the FrameSense output channel.",
        );
      }
    };
    proc.on("error", (err) => fail(err.message));
    proc.stdin.on("error", (err) => fail(err.message));
    proc.on("exit", (code) => fail("Worker exited: " + code));
    return proc;
  }

  request(
    data: object,
    token: vscode.CancellationToken,
  ): Promise<Result | undefined> {
    const proc = this.process ?? this.start();
    const id = ++this.next;
    return new Promise((resolve) => {
      const finish = (result?: Result) => {
        clearTimeout(timer);
        cancel.dispose();
        this.pending.delete(id);
        resolve(result);
      };
      const timer = setTimeout(finish, 30000);
      const cancel = token.onCancellationRequested(() => finish());
      this.pending.set(id, finish);
      proc.stdin.write(JSON.stringify({ ...data, id }) + "\n");
    });
  }

  dispose() {
    const proc = this.process;
    this.process = undefined;
    proc?.kill();
    for (const done of this.pending.values()) done();
  }
}
