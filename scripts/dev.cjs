const { downloadAndUnzipVSCode } = require("@vscode/test-electron");
const { spawn } = require("node:child_process");
const path = require("node:path");

async function main() {
  const root = path.resolve(__dirname, "..");
  const executable = await downloadAndUnzipVSCode("1.105.1");
  const child = spawn(
    executable,
    [
      "--new-window",
      "--skip-welcome",
      "--skip-release-notes",
      "--user-data-dir=" + path.join(root, ".vscode-test", "dev-data"),
      "--extensions-dir=" + path.join(root, ".vscode-test", "dev-extensions"),
      "--extensionDevelopmentPath=" + root,
      path.resolve(process.argv[2] || path.join(root, "examples")),
    ],
    { stdio: "inherit" },
  );
  child.on("error", (error) => {
    console.error(error);
    process.exitCode = 1;
  });
  child.on("exit", (code) => {
    process.exitCode = code ?? 1;
  });
}
main().catch((error) => {
  console.error(error);
  process.exitCode = 1;
});
