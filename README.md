# Urban Heat API QA

This repository is an offline adaptation of a temperature API and Model Context Protocol (MCP) testing project for **FortyGuard**. It demonstrates how to check that a heatmap job and an AI tool report the same temperature statistics.

The public edition uses synthetic readings and runs entirely in memory. It requires no account, API key, network connection or paid credits.

## Run the tests

Use Python 3.10 or newer from the repository root. All dependencies are in the standard library.

```sh
python -m unittest -v
```

The suite contains nine tests. A successful run ends with `OK`.

## What the tests cover

| Scenario | Checks |
|---|---|
| Heatmap lifecycle | A submitted job moves from processing to completion. Repeated reads preserve its result. |
| Spatial resolution | The same rectangle produces 30 cells at 100 m and 80 at 60 m. |
| Summary statistics | Recompute minimum, maximum and mean from the individual tile averages. |
| Tool consistency | Compare the MCP tool summary with a separately submitted REST-style job. Check JSON text against structured output. |
| Environmental series | Check one requested hour and a full day, humidity bounds, missing-value markers and the requested date. |
| Invalid input | Reject open, crossed or empty example rings, impossible dates, invalid times and unknown job IDs. |

## Worked example

For the synthetic 100 m grid, the 30 cell averages range from 24.61 to 29.46 degrees Celsius. Their mean is 27.11 degrees Celsius. Both access paths must return the same summary. The test independently recalculates the mean so a shared aggregation error can still be detected.

## Design and limits

[simulator.py](simulator.py) adapts the local mock from the original project. It seeds the synthetic values from the request, stores jobs in memory and models MCP tool responses. [test_temperature.py](test_temperature.py) contains the example requests and assertions.

The grid covers a bounding rectangle and can extend beyond its edges. Polygon checks cover selected examples only. The tests exercise application logic without HTTP transport, authentication or live service calls.

These results describe the simulator only. This independent portfolio edition excludes the original project reports, account information and live service results. It is not an official FortyGuard release.
