from dockweaver.metrics import paired_bootstrap, summarize_results, wilson_ci


def test_wilson_ci_bounds():
    lo, hi = wilson_ci(0, 10)
    assert 0 <= lo <= hi <= 1
    lo, hi = wilson_ci(10, 10)
    assert lo < 1 and hi > 1 - 1e-9
    assert wilson_ci(0, 0) == (0.0, 1.0)


def test_summarize_results():
    rows = [
        {"build_success": True, "runtime_success": True, "functional_success": True, "validated": True, "debug_rounds": 1, "llm": {"prompt_tokens": 10, "completion_tokens": 5}},
        {"build_success": True, "runtime_success": False, "functional_success": None, "validated": False, "debug_rounds": 3, "llm": {"prompt_tokens": 20, "completion_tokens": 10}},
        {"build_success": False, "runtime_success": False, "functional_success": None, "validated": False, "debug_rounds": 5, "llm": {"prompt_tokens": 30, "completion_tokens": 15}},
    ]
    s = summarize_results(rows)
    assert s["n"] == 3
    assert s["build_success"]["k"] == 2
    assert s["functional_success"]["n_defined"] == 1
    assert s["mean_debug_rounds"] == 3
    assert s["mean_prompt_tokens"] == 20


def test_paired_bootstrap():
    a = {"r1": 1.0, "r2": 1.0, "r3": 0.0}
    b = {"r1": 0.0, "r2": 0.0, "r3": 0.0}
    out = paired_bootstrap(a, b, n_boot=200, seed=1)
    assert out["n"] == 3
    assert out["wins"] == 2
    assert out["mean_diff"] == 2 / 3
    assert out["ci95"][0] >= 0
