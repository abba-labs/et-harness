"""Supplementary no-examples generation, sealed before producing or reading any blind B answers."""
from induce_program import HOME, lock, locked, read_json, save, sha, validate, generate
from unittest.mock import patch

def run():
    p=validate()
    assert not (HOME/"blind").exists()
    (HOME/"zero/empty").mkdir(parents=True)
    save(HOME/"zero/input.json",dict(cases=[]))
    p["inputs"]["zero"]=sha(HOME/"zero/input.json")
    lock(HOME/"zero/control.json",dict(prompt=p["prompt"],protocol=sha(HOME/"protocol.json"),
          generated=sha(HOME/"programs.json"),input=p["inputs"]["zero"],code=sha(__import__("pathlib").Path(__file__)),
          reason="Both primary generators embed what they infer at generation time. Additional check for model priors, no example tasks, results or traces. No second attempts."))
    with patch("induce_program.spec",return_value=p):
        lock(HOME/"zero/done.json",generate("zero"))
if __name__=="__main__":
    run()
