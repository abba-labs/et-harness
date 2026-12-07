from retrieval_holdout_controls import OUT, run_switch
from retrieval_holdout_rtc import with_consumer

with_consumer(OUT / "switch-store", run_switch)
