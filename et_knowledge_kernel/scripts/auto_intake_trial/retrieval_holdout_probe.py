from retrieval_holdout_rtc import with_consumer, ARCHIVE
from manual_prose_replay import save

with_consumer(
    ARCHIVE / "rebuild-probe",
    lambda cfg: save(ARCHIVE / "rebuild-probe" / "callback.json", dict(config=str(cfg))),
)
