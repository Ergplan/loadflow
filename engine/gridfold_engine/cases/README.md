# Networks shipped with the engine

`nz_si_peak_2020.raw`: New Zealand South Island, peak load, August 2020 (PSS/E RAW v32, exported
from DIgSILENT PowerFactory 2019 SP4). Source: Electricity Authority, "PSS/E and RAW files"
(power system analysis datasets). One overflowed field ('****', the magnetising admittance of an
out-of-service transformer) was set to 0; nothing else was changed. Check the Electricity
Authority's terms before sharing the file outside jouleWise.

The engine's solution of this case matches the voltages stored in the file (from PowerFactory)
to within 0.010 pu at every bus; see `tests/test_engine.py::test_nz_cases_match_stored_solution`.
