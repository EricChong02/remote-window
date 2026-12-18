"""回归：条件比较文本须采用原生封装，动态选项含离线回退分支，且全部入口统一打开主屏幕 App。"""
import importlib.util
from pathlib import Path
import pytest


def _load_mod():
    path = Path(__file__).resolve().parents[1] / "scripts/make_ios_shortcuts.py"
    spec = importlib.util.spec_from_file_location("ios_generator", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@pytest.mark.parametrize("mode", ["share", "screenshot"])
def test_condition_operands_use_native_parameter_format(mode):
    mod = _load_mod()
    data = mod.build("https://example.test", "test-only-token", mode)
    conditions = [x["WFWorkflowActionParameters"] for x in data["WFWorkflowActions"]
                  if x["WFWorkflowActionIdentifier"].endswith(".conditional")
                  and x["WFWorkflowActionParameters"]["WFControlFlowMode"] == 0]
    assert len(conditions) == 10
    for item in conditions:
        if "WFConditionalActionString" in item:
            operand = item["WFConditionalActionString"]
            assert isinstance(operand, dict), "裸字符串在 iPhone 中会显示为空比较值"
            assert operand["WFSerializationType"] == "WFTextTokenString"
            assert operand["Value"]["string"] in {"新开对话", "默认"}
            expected = "WFStringContentItem"
        else:
            expected = "WFNumberContentItem"
        value = item["WFInput"]["Variable"]["Value"]
        assert value["Aggrandizements"][0]["CoercionItemClass"] == expected


@pytest.mark.parametrize("mode", ["launch", "share", "screenshot", "voice"])
def test_shortcuts_open_installed_app_not_safari(mode):
    mod = _load_mod()
    data = mod.build("https://example.test", "test-only-token", mode)
    actions = data["WFWorkflowActions"]
    by_id = {x["WFWorkflowActionParameters"].get("UUID"): x for x in actions}
    opens = [x for x in actions if x["WFWorkflowActionIdentifier"].endswith(".openurl")]
    assert len(opens) == 1
    ref = opens[0]["WFWorkflowActionParameters"]["WFInput"]["Value"]["OutputUUID"]
    source = by_id[ref]
    assert source["WFWorkflowActionIdentifier"] == "is.workflow.actions.url"
    url = source["WFWorkflowActionParameters"]["WFURLActionURL"]
    if mode == "launch":
        assert url == "webapp://example.test/_x/#new"
    else:
        assert url["WFSerializationType"] == "WFTextTokenString"
        value = url["Value"]
        assert value["string"] == "webapp://example.test/_x/#s\ufffc"
        attachment = next(iter(value["attachmentsByRange"].values()))
        source = by_id[attachment["OutputUUID"]]
        assert source["WFWorkflowActionParameters"]["WFDictionaryKey"] == "num"
        assert all(x["WFWorkflowActionParameters"].get("WFDictionaryKey") != "url" for x in actions)
    for action in actions:
        if action["WFWorkflowActionIdentifier"].endswith(".downloadurl"):
            wfurl = action["WFWorkflowActionParameters"]["WFURL"]
            if isinstance(wfurl, dict):
                assert wfurl["WFSerializationType"] == "WFTextTokenString"
                assert wfurl["Value"]["string"].startswith("https://example.test/_x/q/")
            else:
                assert wfurl.startswith("https://example.test/_x/q/")
    assert mod.desktop_url("https://example.test/prefix", "new") == "webapp://example.test/prefix/_x/#new"


@pytest.mark.parametrize("mode", ["share", "screenshot"])
def test_shortcuts_include_dynamic_models_efforts_projects_and_fallback_lists(mode):
    mod = _load_mod()
    data = mod.build("https://example.test", "test-only-token", mode)
    actions = data["WFWorkflowActions"]
    menus = [x["WFWorkflowActionParameters"].get("WFMenuItems") for x in actions
             if x["WFWorkflowActionIdentifier"].endswith(".choosefrommenu")
             and x["WFWorkflowActionParameters"].get("WFControlFlowMode") == 0]
    assert ['发送', '修改要求', '更换模型', '思考深度', '选择项目', '补充已有任务／新开', '选择任务模板'] in menus
    lists = [x["WFWorkflowActionParameters"].get("WFItems") for x in actions
             if x["WFWorkflowActionIdentifier"].endswith(".list")]
    assert mod.FALLBACK_MODELS in lists
    assert mod.FALLBACK_EFFORTS in lists
    assert mod.FALLBACK_PROJECTS in lists
    assert mod.FALLBACK_TEMPLATES in lists
    # POST 表单包含 model / effort / project 字段
    post = next(x["WFWorkflowActionParameters"] for x in actions
                if x["WFWorkflowActionIdentifier"].endswith(".downloadurl")
                and x["WFWorkflowActionParameters"].get("WFHTTPMethod") == "POST")
    keys = [item["WFKey"]["Value"]["string"] for item in post["WFFormValues"]["Value"]["WFDictionaryFieldValueItems"]]
    for expected in ("text", "target", "project", "template", "model", "effort", "file"):
        assert expected in keys
