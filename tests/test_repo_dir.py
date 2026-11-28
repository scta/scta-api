"""Repo folders are found without regard to case (resolve.repo_dir): the graph lower-cases repo names."""

from scta_api import config, resolve


def test_repo_names_match_without_regard_to_case(monkeypatch, tmp_path):
    monkeypatch.setattr(config, "TEXTS_DIR", tmp_path)
    monkeypatch.setattr(resolve, "_folders", {})
    (tmp_path / "Gi9qrR" / "l1-d3p1q2").mkdir(parents=True)
    (tmp_path / "plaoul").mkdir()
    doc = "https://github.com/scta-texts/gi9qrr/raw/master/l1-d3p1q2/l1-d3p1q2.xml#p1"
    assert resolve.local_path(doc) == (tmp_path / "Gi9qrR" / "l1-d3p1q2" / "l1-d3p1q2.xml", "p1")
    assert resolve.repo_dir("plaoul") == tmp_path / "plaoul"  # exact names need no listing
    (tmp_path / "NewRepo").mkdir()  # added later, e.g. by the texts sync: found on the next miss
    assert resolve.repo_dir("newrepo") == tmp_path / "NewRepo"
    assert resolve.repo_dir("missing") == tmp_path / "missing"  # unknown: the name as given (no file)
