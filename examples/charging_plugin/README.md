# Example Charging Optimizer Plugin (`example_edf`)

A minimal, runnable external charging optimizer package demonstrating the
`ChargingOptimizer` protocol, `portev.charging_optimizers` entry-point discovery,
and the official `assert_optimizer_conformance` conformance test harness.

See [`docs/guides/charging-plugin-guide.md`](../../docs/guides/charging-plugin-guide.md)
for the full walkthrough.

## Verify in 10 seconds

From the repository root:

```bash
uv run pytest examples/charging_plugin/tests -v
```
