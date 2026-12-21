"""rule_templates.py - 内置的 Agent 规则模板。

模板只解决「常见本地 AI 工具第一次接入」这一步：把已知进程名或命令行特征
预填进 RuleDialog，用户仍然可以改，再用「试算匹配」确认。它不是绕过匹配
语义的捷径——`to_rule()` 产出的就是普通规则 dict。

为什么不在模板里放裸 node.exe / python.exe：
  这两类宿主进程几乎每个项目都有，只填进程名会一次性误收所有 Node/Python
  程序。涉及宿主的模板必须带命令行关键字，且关键字要足够具体。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Dict, Tuple


@dataclass(frozen=True)
class RuleTemplate:
    id: str
    name: str
    vendor: str
    summary: str
    process_names: Tuple[str, ...] = ()
    exe_keywords: Tuple[str, ...] = ()
    cmdline_keywords: Tuple[str, ...] = ()
    cmdline_patterns: Tuple[str, ...] = ()
    exclude_keywords: Tuple[str, ...] = ()
    parent_names: Tuple[str, ...] = ()
    publishers: Tuple[str, ...] = ()
    mcp: bool = False
    include_children: bool = True

    @property
    def match_hint(self) -> str:
        """给模板列表用的一行匹配依据，避免用户只看到产品名。"""
        parts = []
        if self.process_names:
            parts.append("进程 " + ", ".join(self.process_names))
        if self.parent_names:
            parts.append("父进程 " + ", ".join(self.parent_names))
        if self.publishers:
            parts.append("发布者含 " + ", ".join(self.publishers))
        if self.exe_keywords:
            parts.append("路径含 " + ", ".join(self.exe_keywords))
        if self.cmdline_keywords:
            parts.append("命令行含 " + ", ".join(self.cmdline_keywords))
        if self.cmdline_patterns:
            parts.append("命令行通配 " + ", ".join(self.cmdline_patterns))
        if self.mcp:
            parts.append("MCP 服务器")
        return "；".join(parts)

    def to_rule(self) -> Dict[str, Any]:
        """转成 RuleDialog / Config 共用的普通规则结构（不含 id）。"""
        return {
            "name": self.name,
            "vendor": self.vendor,
            "process_names": list(self.process_names),
            "parent_names": list(self.parent_names),
            "publishers": list(self.publishers),
            "exe_keywords": list(self.exe_keywords),
            "cmdline_keywords": list(self.cmdline_keywords),
            "cmdline_patterns": list(self.cmdline_patterns),
            "exclude_keywords": list(self.exclude_keywords),
            "mcp": self.mcp,
            "enabled": True,
            "include_children": self.include_children,
        }


TEMPLATES: Tuple[RuleTemplate, ...] = (
    RuleTemplate(
        id="tpl-ollama",
        name="Ollama",
        vendor="Ollama",
        summary="本地大模型运行时，常驻托盘并加载模型；适合观察它占用的工作集。",
        process_names=("ollama.exe", "ollama app.exe"),
    ),
    RuleTemplate(
        id="tpl-lm-studio",
        name="LM Studio",
        vendor="LM Studio",
        summary="本地模型桌面端；主进程之外还有 CLI/辅助进程，默认合并子进程。",
        process_names=("lm studio.exe", "lms.exe"),
    ),
    RuleTemplate(
        id="tpl-jan",
        name="Jan",
        vendor="Jan",
        summary="本地优先的模型客户端，Electron 桌面端。",
        process_names=("jan.exe",),
    ),
    RuleTemplate(
        id="tpl-gpt4all",
        name="GPT4All",
        vendor="Nomic AI",
        summary="离线模型客户端，适合和 Ollama 分开统计。",
        process_names=("gpt4all.exe",),
    ),
    RuleTemplate(
        id="tpl-cherry-studio",
        name="Cherry Studio",
        vendor="Cherry Studio",
        summary="多模型桌面客户端，进程名带空格，按完整进程名匹配。",
        process_names=("cherry studio.exe",),
    ),
    RuleTemplate(
        id="tpl-chatbox",
        name="Chatbox",
        vendor="Chatbox",
        summary="多模型聊天客户端，Electron 桌面端。",
        process_names=("chatbox.exe",),
    ),
    RuleTemplate(
        id="tpl-anythingllm",
        name="AnythingLLM",
        vendor="Mintplex Labs",
        summary="本地知识库/模型桌面端，默认合并其辅助进程。",
        process_names=("anythingllm.exe",),
    ),
    RuleTemplate(
        id="tpl-msty",
        name="Msty",
        vendor="Msty",
        summary="本地与在线模型聚合客户端。",
        process_names=("msty.exe",),
    ),
    RuleTemplate(
        id="tpl-witsy",
        name="Witsy",
        vendor="Witsy",
        summary="桌面 AI 助手，Electron 应用。",
        process_names=("witsy.exe",),
    ),
    RuleTemplate(
        id="tpl-open-webui",
        name="Open WebUI",
        vendor="Open WebUI",
        summary="浏览器访问的本地 Web UI；只按命令行关键字识别，不填 python 宿主名。",
        cmdline_keywords=("open-webui", "open_webui"),
    ),
    RuleTemplate(
        id="tpl-comfyui",
        name="ComfyUI",
        vendor="ComfyUI",
        summary="本地图像生成工作流；只按命令行里的 comfyui 识别，避免误收普通 Python。",
        cmdline_keywords=("comfyui",),
    ),
    RuleTemplate(
        id="tpl-n8n",
        name="n8n",
        vendor="n8n",
        summary="本地自动化工作流；只按命令行关键字 n8n 识别，不填 node 宿主名。",
        cmdline_keywords=("n8n",),
    ),
    RuleTemplate(
        id="tpl-flowise",
        name="Flowise",
        vendor="Flowise",
        summary="本地 LLM 流程编排；只按命令行关键字 flowise 识别，不填 node 宿主名。",
        cmdline_keywords=("flowise",),
    ),
    RuleTemplate(
        id="tpl-librechat",
        name="LibreChat",
        vendor="LibreChat",
        summary="自托管聊天前端；只按命令行关键字 librechat 识别，不填 node 宿主名。",
        cmdline_keywords=("librechat",),
    ),
    # ---------- v0.55.0（AP36）：本地推理 / 模型服务模板扩充 ----------
    RuleTemplate(
        id="tpl-vllm",
        name="vLLM",
        vendor="vLLM",
        summary="高吞吐本地推理服务；按命令行里的 vllm 识别（vllm serve / -m vllm）。",
        cmdline_keywords=("vllm",),
    ),
    RuleTemplate(
        id="tpl-llama-cpp",
        name="llama.cpp",
        vendor="ggml-org",
        summary="GGUF 本地推理（llama-server / llama-cli 及 llama.cpp 目录）；只填具体可执行名。",
        process_names=("llama-server.exe", "llama-cli.exe", "llama-bench.exe"),
        exe_keywords=("llama.cpp", "llama-server", "llama-cli"),
        cmdline_keywords=("llama-server", "llama.cpp"),
    ),
    RuleTemplate(
        id="tpl-sd-webui-forge",
        name="SD WebUI Forge",
        vendor="lllyasviel",
        summary="Stable Diffusion WebUI Forge；按目录名或 --forge 参数识别，不填 python 宿主名。",
        exe_keywords=("stable-diffusion-webui-forge", "sd-webui-forge", "webui-forge"),
        cmdline_keywords=("stable-diffusion-webui-forge", "webui-forge", "--forge"),
    ),
    RuleTemplate(
        id="tpl-continue",
        name="Continue",
        vendor="Continue",
        summary="VS Code / JetBrains 编程助手扩展及其本地服务；按 .continue 目录与 continue.dev 关键字识别。",
        cmdline_keywords=("continue.dev", "continue.continue", ".continue", "continue-proxy"),
    ),
    RuleTemplate(
        id="tpl-litellm",
        name="LiteLLM",
        vendor="BerriAI",
        summary="统一的 LLM 代理网关（litellm / litellm.proxy）。",
        process_names=("litellm.exe",),
        cmdline_keywords=("litellm",),
    ),
    RuleTemplate(
        id="tpl-localai",
        name="LocalAI",
        vendor="LocalAI",
        summary="本地 OpenAI 兼容推理服务（local-ai / localai）。",
        process_names=("local-ai.exe", "localai.exe"),
        exe_keywords=("localai",),
        cmdline_keywords=("local-ai",),
    ),
    RuleTemplate(
        id="tpl-text-generation-webui",
        name="Text Generation WebUI",
        vendor="oobabooga",
        summary="oobabooga 文本生成 WebUI；按目录名或模块名识别，不填 python 宿主名。",
        exe_keywords=("text-generation-webui", "text_generation_webui"),
        cmdline_keywords=("text-generation-webui", "text_generation_webui"),
    ),
    RuleTemplate(
        id="tpl-tabbyapi",
        name="TabbyAPI / TabbyML",
        vendor="TabbyML",
        summary="本地代码补全模型服务（tabbyapi / tabby serve）。",
        process_names=("tabby.exe",),
        cmdline_keywords=("tabbyapi", "tabby serve", "tabby_api"),
    ),
)

TEMPLATES_BY_ID: Dict[str, RuleTemplate] = {item.id: item for item in TEMPLATES}


def get_template(template_id: str) -> RuleTemplate:
    return TEMPLATES_BY_ID[template_id]


def template_names() -> Tuple[str, ...]:
    return tuple(item.name for item in TEMPLATES)
