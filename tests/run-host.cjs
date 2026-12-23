const path = require("node:path");
const { runTests } = require("@vscode/test-electron");
runTests({
  version: "1.105.1",
  extensionDevelopmentPath: path.resolve(__dirname, ".."),
  extensionTestsPath: path.resolve(__dirname, "host.cjs"),
  launchArgs: [
    "--disable-extensions",
    "--disable-workspace-trust",
    "--skip-welcome",
    "--skip-release-notes",
    path.resolve(__dirname, "../examples"),
  ],
}).catch((e) => {
  console.error(e);
  process.exitCode = 1;
});
