# Bell and GHZ review checkpoint

The archive manifest identifies the exact source revision and payload checksums. The archive contains the offline research source, tests, environment pins and reproducibility instructions. Both the ideal and calibration-snapshot runs use local computation. The fake target and its calibration timestamp describe a bundled simulation input.

## Suggested verification sequence

1. Install the classroom requirements in a clean Python 3.12 environment. Run the Bell and GHZ tests and reproduce their ideal JSON records.
2. In a separate Python 3.12 environment, install the optional Runtime requirements, run pip check and execute the research Runtime smoke tests. Reproduce the fake Bell and GHZ records and the GHZ plot using the commands in the [research README](README.md).
3. Inspect the [Bell reconciliation](BELL_RECONCILIATION.md) and [GHZ evidence](GHZ_RESULTS.md). Exercise an altered Bell circuit fingerprint against a retained manifest, a malformed JSON input, and the GHZ readout and observable-order controls.
4. Check all nine measurement circuits at each combination of width, level and seed. The expected sweep has 324 circuits. In the predeclared primary comparison, compare the raw counts and derived limits to the documented values. The limits are per state and depend on the stated measurement assumptions.
5. Record exact commands, Python and package versions, and observed outcomes. Identify mathematical checks, source inspection, and actual Qiskit execution separately.

## Physical execution remains a separate milestone

The research package defaults to credential-free execution. Use the [manual authentication procedure](AUTHENTICATION.md) from an owner-controlled terminal with explicit, privately entered credentials only when checking authenticated reachability. Authentication and dashboard capacity have different acceptance criteria. The owner checks current Open Plan quota in the dashboard immediately before any later, separately authorized execution. Discover backend availability at the time of that check. Account and workload identifiers belong in private operator records.

The proposed physical pilot remains Sampler-only with 768 executions. The campaign allocation is 360 seconds, with a 240-second reserve conditional on a full 600-second standard allocation at execution time. The [usage model](EXPERIMENT_PROTOCOL.md#future-hardware-stages) documents target-specific repricing and the remaining authorization, transport, deduplication and usage-reconciliation gates.
