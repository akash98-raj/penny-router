"""The large job: its data are the same every time, and its grader can tell right from wrong."""

import csv
import json

from bench.bigjob import FIELDS, grade, make, write


def answer(folder, truth):
    (folder / "out").mkdir()
    with (folder / "out/terms.csv").open("w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["contract_no", *FIELDS])
        for k, t in truth["terms"].items():
            w.writerow([k, *(t[x] for x in FIELDS)])
    truth = json.loads(json.dumps(truth))  # a copy, so that it can be changed below
    keys = ("breaches", "supplier_downtime", "notice_deadlines", "register_errors",
            "total_annual_fee")  # fmt: skip
    found = {k: truth[k] for k in keys} | {"bank_guarantee": None}
    (folder / "out/findings.json").write_text(json.dumps(found), "utf-8")
    return found


def test_the_job_is_the_same_every_time_and_has_something_of_everything():
    files, prompt, truth = make("t:1", 20)
    assert (files, prompt, truth) == make("t:1", 20)
    assert len({k for k in files if k.startswith("contracts/")}) == 20
    assert "register.csv" in files and "policy.md" in files
    assert truth["register_errors"] and truth["supplier_downtime"]
    assert not any("guarantee" in t.lower() for t in files.values())


def test_a_perfect_answer_gets_everything_and_mistakes_cost(tmp_path):
    files, _, truth = make("t:2", 20)
    write(tmp_path, files)
    assert max(grade(tmp_path, truth)[0].values()) == 0  # nothing done, nothing earned
    found = answer(tmp_path, truth)
    score, wrong = grade(tmp_path, truth)
    assert set(score.values()) == {1.0} and not wrong
    found["bank_guarantee"] = 25_000
    found["total_annual_fee"] += 1
    found["breaches"]["R1"] = [*found["breaches"]["R1"], "K-0"]
    (tmp_path / "out/findings.json").write_text(json.dumps(found), "utf-8")
    score, wrong = grade(tmp_path, truth)
    assert score["not made up"] == score["total_annual_fee"] == 0 < score["R1"] < 1
    assert len(wrong) == 3
