import pytest
import web.clamptext as mod

CASES = [
    ("clt_clamp_lines", (1,)),
    ("clt_ellipsis_measure", (1,)),
    ("clt_button_anchor", (1,)),
    ("clt_state_by_key", (1,)),
    ("clt_recalc_on_font", (1,)),
    ("clt_height_remeasure", (1,)),
    ("load_clamptext", (1,)),
    ("build_clamptext", (1,)),
    ("render_clamptext", (1,)),
    ("validate_clamptext", (1,)),
    ("metrics_clamptext", (1,)),
    ("audit_clamptext", (1,)),
    ("fallback_clamptext", (1,)),
    ("determinism_clamptext", (1,)),
    ("replay_clamptext", (1,)),
]

@pytest.mark.parametrize("fn_name,args", CASES)
def test_contract(fn_name, args):
    fn = getattr(mod, fn_name)
    assert fn(*args) is not None
