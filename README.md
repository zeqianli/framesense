# FrameSense

Column completions for Polars and Altair in Python scripts and Python notebook cells. Type an opening quote in a field argument, or use **Trigger Suggest** inside a string. Column types appear when known.

## Install the development build in VS Code or VSCodium

Install the local VSIX once to use FrameSense in your usual editor windows, including after restarts. No Marketplace account or publishing step is required. For a temporary session that runs from source, see [Run locally in development mode](#run-locally-in-development-mode).

### 1. Get the VSIX

If you already have `framesense-0.1.0.vsix`, skip to step 2. To build it from this checkout, install Node.js 22+ and npm, then run these commands from the repository root.

```sh
npm ci
npm run package
```

The build writes `framesense-0.1.0.vsix` to the repository root. The filename follows the version in `package.json`.

### 2. Install in your editor

1. Install [uv](https://docs.astral.sh/uv/) on the machine where FrameSense will run.
2. Open VS Code or VSCodium 1.96+ and switch to the profile you want to use.
3. Open the Command Palette with **Cmd+Shift+P** on macOS or **Ctrl+Shift+P** on Windows or Linux.
4. Choose **Extensions: Install from VSIX…**, select the local `.vsix` file, and reload the window if prompted.

Alternatively, run the command for your editor from the folder containing the VSIX. These commands target the default profile.

```sh
# VS Code
code --install-extension ./framesense-0.1.0.vsix

# VSCodium
codium --install-extension ./framesense-0.1.0.vsix
```

If the command is unavailable, use the Command Palette steps above. On macOS, you can also replace `codium` with `/Applications/VSCodium.app/Contents/Resources/app/bin/codium`.

### 3. Verify, update or uninstall

- **Verify** by opening a Python file in a trusted workspace. Paste the [example](#example), change `y="total:Q"` to `y=""` in the bar chart, and run **Trigger Suggest** between the quotes. Expect `region` and `total`. The first request may take a moment while uv sets up the private Python environment. If it fails, check **Output → FrameSense** and set `framesense.uvPath` to the full path to uv if needed.
- **Update** after source changes by running `npm run package` again, then installing the new VSIX and running **Developer: Reload Window**. For a rebuild with the same version number, append `--force` to the CLI install command. The installed copy does not track edits in the checkout.
- **Uninstall** by opening the Extensions view in the same profile, finding **FrameSense**, and choosing **Uninstall**.

## Run locally in development mode

Use this mode for personal development. FrameSense runs from this checkout in a separate **Extension Development Host** window. Closing that window ends the session. Your normal editor profile stays unchanged. No VSIX, Marketplace account or publishing step is needed.

### Quick start from a terminal

From the repository root with Node.js 22+, npm and uv installed, run the following commands. Skip `npm ci` if dependencies are already installed.

```sh
npm ci
npm run dev
```

This launches the examples in a dedicated VS Code development profile under `.vscode-test/`. It reuses the host test build of VS Code, downloading it on first use if needed. To open your own folder instead, run `npm run dev -- /absolute/path/to/project`. The isolated profile has its own extensions and settings.

### F5 in your existing editor

1. Open the **framesense** folder in VSCodium or VS Code 1.96+. Open the repository root containing `.vscode/launch.json` and `package.json`. Use a trusted workspace.
2. With Node.js 22+, npm and [uv](https://docs.astral.sh/uv/) installed, run `npm ci` in the integrated terminal. Repeat this when the npm lockfile changes.
3. Press **F5** (on some Macs, **Fn+F5**) or choose **Run and Debug → Run FrameSense locally**. The build task compiles TypeScript, then the development window opens the `examples/` folder.
4. In that window, open `analysis.py`. In `summary.plot.bar(...)`, replace the entire `x` value with an empty string. Place the cursor between the quotes and run **Trigger Suggest**. Expect `region`, `total` and `orders`. You can also open `exploration.ipynb` and request suggestions without running any cells.

The first completion starts a local worker. UV may download Python 3.12 and the locked Polars version into a private environment. It leaves your project's dependencies alone. If startup fails, check **Output → FrameSense** in the development window. Set `framesense.uvPath` to the absolute UV executable path if needed.

### Use your own project

In the development window choose **File → Open Folder…** and open your analysis project in the same window. Alternatively, launch directly from a terminal at the FrameSense repository root. Replace the last argument with your project directory.

```sh
npm run build
/Applications/VSCodium.app/Contents/Resources/app/bin/codium --new-window \
  --extensionDevelopmentPath="$PWD" "$PWD/examples"
```

For VS Code with the shell command installed, use `code` in place of the full VSCodium executable path. Keep the FrameSense checkout in place while using it.

### Edit and reload

- For TypeScript edits, run `npm run watch` in the repository terminal. After compilation finishes, run **Developer: Reload Window** in the development window. Source maps allow breakpoints in `src/`.
- After Python worker edits, reload the development window to restart the worker. No TypeScript rebuild is needed.
- For launch configuration or manifest changes, stop debugging and press **F5** again. F5 rebuilds automatically.

## Example

Try this snippet in a Python editor. Delete the contents of a field string and invoke **Trigger Suggest**.

```python
import polars as pl
import altair as alt

df = pl.DataFrame({"region": ["East"], "units": [3], "price": [8.5]})
summary = (
    df.with_columns(revenue=pl.col("units") * pl.col("price"))
    .group_by("region")
    .agg(total=pl.col("revenue").sum())
)
summary.plot.bar(x="region:N", y="total:Q")
alt.Chart(summary).mark_bar().encode(x="region:N", y=alt.Y("total:Q"))
```

Inside the aggregation, `revenue` is available. In either chart, the available fields are `region` and `total`. More examples live in the repository's `examples/` directory. Run them with that directory as the working directory.

## How tracing works

FrameSense sends the document prefix and preceding Python cells to the local worker. Python's tokenizer and AST parser handle syntax. The worker closes unfinished brackets and inserts a cursor marker, walks assignments backward, and reconstructs allowlisted expressions on empty Polars LazyFrames. Polars resolves the plan with `collect_schema()`. Source text is never passed to eval or exec. The worker has no access to project imports through the tracing API.

- Supported contexts include indexing, `pl.col`, projections, filters, grouping, aggregations, joins, sorting, renaming, chained `df.plot.bar` calls and native Altair encodings. Aliases and common selectors are supported. A standalone `pl.col` needs an enclosing frame operation.
- Local paths resolve relative to the document directory, or the first workspace folder for untitled files. Access defaults to the containing workspace, or the document directory for a loose file. Parquet and IPC use schema metadata. CSV and TSV use a bounded header reader (UTF-8, 64 KiB limit). Supply `separator="\t"` for TSV. CSV types are unknown unless supplied, so type selectors may be incomplete.
- Write calls, sinks, callbacks and arbitrary functions have no execution path. Unrelated statements are skipped. Unknown transformations can suppress completions. Calls such as `collect()` are treated as schema-preserving markers.
- The worker uses its own pinned Polars version. Complex control flow, custom functions, dynamic pivots, globs, remote URLs, cross-file imports, many notebook magics and Altair transforms are outside this release. Errors earlier in the current cell or script may prevent parsing. Runtime objects in ordinary Python processes are not inspected.

## Optional Jupyter inspection

Static completion works without a running kernel, using preceding cells in document order. To include existing eager Polars DataFrames from a trusted kernel, enable `framesense.jupyter.liveInspection` in user settings and run **FrameSense: Refresh Notebook Schemas** with an idle Python notebook active. The Microsoft Jupyter extension must expose kernel access and may ask permission.

This command runs a fixed probe in the kernel. It reads public variable names, column names and types from exact Polars DataFrame objects. It skips LazyFrames, ignores other objects and returns no rows. A snapshot overrides earlier cells, and assignments above the cursor in the current cell take priority. Refresh after running more cells. A kernel status change away from idle clears the snapshot. Only use this option with a kernel you trust.

Disable local file inspection with `framesense.fileMetadata.enabled`. External paths require `framesense.fileMetadata.allowExternalPaths` in user settings. Disable all completion tracing with `framesense.staticTracing.enabled`.

## Tests

- `npm test` builds TypeScript and runs the Python tests.
- `npm run test:host` downloads an isolated VS Code test build and checks script and notebook completions.
- `npm run test:kernel` checks the optional probe in a disposable IPython kernel.
