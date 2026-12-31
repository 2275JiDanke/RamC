"""规则模板：模板必须真的能被匹配器消费，且不能把宿主进程一网打尽。"""

from __future__ import annotations

from app.core.matcher import first_match
from app.core.rule_templates import TEMPLATES, get_template, template_names


def test_template_ids_names_and_match_sources_are_unique():
    ids = [item.id for item in TEMPLATES]
    names = list(template_names())

    assert len(ids) == len(set(ids))
    assert len(names) == len(set(names))
    assert len(TEMPLATES) >= 10
    for template in TEMPLATES:
        assert template.process_names or template.exe_keywords or template.cmdline_keywords, (
            f"{template.id} 没有任何匹配依据"
        )


def test_host_templates_never_match_on_bare_host_name():
    """node/python 是宿主名，一旦写进 process_names 会吞掉所有同类程序。

    匹配器对「进程名」和「命令行」是或关系，所以宿主模板必须在进程名上留空，
    只靠更具体的命令行关键字命中。
    """
    for template in TEMPLATES:
        assert not ({"node.exe", "python.exe", "pythonw.exe"} & set(template.process_names)), (
            f"{template.id} 不能把宿主进程名当匹配依据"
        )


def test_template_to_rule_is_matcher_compatible():
    template = get_template("tpl-n8n")
    rule = template.to_rule()
    rule["id"] = "custom_n8n"

    hit, reason = first_match(
        [rule],
        "node.exe",
        r"node C:\Users\me\AppData\Roaming\npm\node_modules\n8n\bin\n8n",
        r"c:\program files\nodejs\node.exe",
    )
    assert hit is rule
    assert reason.startswith("关键字")

    unrelated, _ = first_match(
        [rule],
        "node.exe",
        r"node C:\work\my-own-script\index.js",
        r"c:\program files\nodejs\node.exe",
    )
    assert unrelated is None, "普通 node 进程不能被 n8n 模板收走"


def test_specific_templates_match_process_names_case_insensitively():
    rule = get_template("tpl-ollama").to_rule()
    rule["id"] = "custom_ollama"

    hit, _reason = first_match(
        [rule], "ollama app.exe", "", r"c:\users\me\appdata\local\programs\ollama\ollama app.exe"
    )
    assert hit is rule
