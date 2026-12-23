"""Run via npm run test:kernel. Exercise the shipped probe in a disposable kernel."""

import json
import re
import sys
from pathlib import Path

from jupyter_client import KernelManager

probe = re.search(
    r"const PROBE = `([^`]+)`",
    (Path(__file__).parents[1] / "src/kernel.ts").read_text(),
)[1]
manager = KernelManager(kernel_name="python3")
manager.kernel_spec.argv[0] = sys.executable
manager.start_kernel()
client = manager.blocking_client()
client.start_channels()
try:
    client.wait_for_ready(timeout=30)

    def execute(code):
        outputs = []
        reply = client.execute_interactive(
            code,
            timeout=20,
            output_hook=lambda msg: outputs.append(msg["content"].get("text", "")),
        )
        assert reply["content"]["status"] == "ok", reply["content"]
        return "".join(outputs)

    execute("""import polars as pl
class Trap:
    @property
    def schema(self):
        raise AssertionError('unrelated object inspected')
other = Trap()
df = pl.DataFrame({'region':['North'],'quantity':[2]})
lf = df.lazy()
""")
    output = execute(probe)
    assert json.loads(output.split("FRAMESENSE_JSON=")[1]) == {
        "df": {"region": "String", "quantity": "Int64"}
    }
    print("Kernel snapshot check passed")
finally:
    client.stop_channels()
    manager.shutdown_kernel(now=True)
