const v = require("vscode");
const assert = require("node:assert/strict");
exports.run = async function () {
  await v.extensions.getExtension("framesense-local.framesense").activate();
  async function check(doc, expected) {
    const result = await v.commands.executeCommand(
      "vscode.executeCompletionItemProvider",
      doc.uri,
      doc.positionAt(doc.getText().length),
    );
    const items = result.items.filter((i) =>
      i.detail?.startsWith("FrameSense"),
    );
    assert.deepEqual(items.map((i) => i.label).sort(), expected.sort());
    assert.equal(items[0].insertText, items[0].label);
  }
  const script = await v.workspace.openTextDocument({
    language: "python",
    content:
      "df = pl.read_csv('sales.csv')\ndf.group_by('region').agg(total=pl.col('price').sum()).plot.bar(x=\"",
  });
  await check(script, ["region", "total"]);
  const cells = [
    "df=pl.DataFrame({'one':[1], 'two':[2]})",
    "alt.Chart(df).mark_bar().encode(color=alt.Color('",
  ];
  const data = new v.NotebookData(
    cells.map(
      (s) => new v.NotebookCellData(v.NotebookCellKind.Code, s, "python"),
    ),
  );
  const notebook = await v.workspace.openNotebookDocument(
    "jupyter-notebook",
    data,
  );
  await check(notebook.cellAt(1).document, ["one", "two"]);
  console.log("FrameSense host checks passed");
};
