# -*- coding: utf-8 -*-
"""
模型无关 LLM 客户端：支持 DeepSeek、Qwen 等任意 OpenAI 兼容 API。
================================================================
⛔ 永久安全禁令（全项目强制生效）：禁止任何爬虫/联网抓取政府官网法条；
   本文件只调用用户自行配置的 LLM API，不访问任何政府/司法网站。

【防幻觉关键约束（合同审查专项，见 config.py）】
- 只调用 OpenAI 兼容的 chat.completions 接口，禁止使用 Responses 接口；
- temperature=0.1、top_p=0.3，最大限度压制自由发挥；
- 强制关闭 thinking 思考模式：不传 reasoning_effort、不携带任何深度思考开关
  （思考模式会破坏结构化输出并触发模型内置知识库幻觉）；
- max_tokens 取自 config（需容纳完整审查报告）。
未配置 LLM_API_KEY 时不伪造输出：chat() 抛 LLMConfigError，由上层如实告知用户。

【错误协议（异常优先）】
- chat() 失败抛 LLMError 子类（LLMConfigError/LLMTimeoutError/LLMRateLimitError/
  LLMCallError），上层按类型处理，不再依赖字符串前缀匹配
  （原 "[LLM_TIMEOUT]..." 约定在模型输出恰好以 "[" 开头时会被误判为错误）；
- chat_safe() 兼容包装：捕获异常并返回旧版字符串标记，供模式B~E等既有路径
  保持原行为不变；新代码一律使用 chat() 的异常协议。
"""
from typing import List, Optional

import config


class LLMError(Exception):
    """LLM 调用异常基类。user_notice：转给用户的可读提示（不透出堆栈）"""
    user_notice = "大模型服务暂时不可用，请稍后重试"


class LLMConfigError(LLMError):
    """未配置 LLM_API_KEY"""
    user_notice = ("未配置 LLM_API_KEY：合同审查由 DeepSeek 外接API驱动，请在项目根目录复制 "
                   ".env.example 为 .env 填入 LLM_API_KEY 后重启服务。")


class LLMTimeoutError(LLMError):
    """超时"""
    user_notice = "大模型服务繁忙，请稍后重试；多次失败请联系管理员检查服务状态"


class LLMRateLimitError(LLMError):
    """限流"""
    user_notice = LLMTimeoutError.user_notice


class LLMCallError(LLMError):
    """其它调用失败"""
    user_notice = "大模型服务暂时不可用，请稍后重试"


class LLMContextOverflowError(LLMError):
    """token超限/上下文过长（合同+法条总长超模型上下文）：不重试，提示拆分文档"""
    user_notice = config.DOC_TOO_LONG_NOTICE


class LLMClient:
    def __init__(self):
        self.api_key = config.LLM_API_KEY
        self.base_url = config.LLM_BASE_URL
        self.model = config.LLM_MODEL
        self.offline = not self.api_key
        # 【性能】连接复用：OpenAI 客户端实例持有 HTTP 连接池，整个进程共用一个实例，
        # 避免每次调用重建 TCP/TLS 连接（原先每次 _create 都新建客户端）
        self._client = None

    def _get_openai_client(self):
        if self._client is None:
            from openai import OpenAI
            self._client = OpenAI(api_key=self.api_key, base_url=self.base_url,
                                  timeout=config.LLM_TIMEOUT)
        return self._client

    def chat(self, system: str, user: str, history: Optional[List[dict]] = None,
             stream_callback=None, json_mode: bool = False) -> str:
        """stream_callback：可选的流式增量回调 fn(delta_text)。
        - 提供 callback 时走 stream 流式模式，逐字回调用于前端实时预览，最终返回完整文本；
        - callback 为 None 时走一次性完整返回逻辑；
        - 流式过程中任何异常自动降级为一次性完整返回，保证可用性。
        json_mode=True（P0-4）：请求携带 response_format=json_object 强制模型输出标准JSON；
        服务商不支持该参数时自动去掉并重试一次（兜底）。
        失败抛 LLMError 子类（异常协议；需要旧版字符串标记的路径用 chat_safe）。"""
        if self.offline:
            raise LLMConfigError()
        # 【性能埋点】每次大模型调用自动计时（kind=llm，标注为外部API调用；用途名来自调用方llm_purpose标注）
        from multi_agents import performance as _perf
        purpose = _perf.current_llm_purpose()
        with _perf.step(f"大模型调用｜{purpose}", "llm",
                        {"prompt_chars": len(system) + len(user), "model": self.model,
                         "stream": stream_callback is not None, "json_mode": json_mode}):
            if stream_callback is None:
                return self._chat_raw(system, user, history, json_mode=json_mode)
            return self._chat_stream_raw(system, user, history, stream_callback, json_mode=json_mode)

    def chat_safe(self, system: str, user: str, history: Optional[List[dict]] = None,
                  stream_callback=None, json_mode: bool = False) -> str:
        """兼容包装：与 chat() 同参，但失败时返回旧版字符串标记而非抛异常。
        仅供模式B~E等既有调用点保持原行为；新代码请用 chat() 并按异常类型处理。"""
        try:
            return self.chat(system, user, history, stream_callback, json_mode)
        except LLMConfigError:
            return self._config_notice()
        except LLMTimeoutError:
            return "[LLM_TIMEOUT] 大模型服务响应超时"
        except LLMRateLimitError:
            return "[LLM_RATE_LIMIT] 大模型服务繁忙（触发限流）"
        except LLMError as e:
            return f"[LLM调用失败] {e}"

    @staticmethod
    def _classify_and_raise(e: Exception):
        """把底层异常分类为类型化 LLMError（原为字符串标记，此处为唯一分类点）"""
        s = str(e).lower()
        # token超限/上下文过长优先判定（不重试，上层提示"文档过长"）
        token_kw = ("max_tokens", "maximum context", "context length", "too many tokens",
                    "input length", "longer than", "token limit", "prompt is too long")
        if any(k in s for k in token_kw):
            raise LLMContextOverflowError(str(e)) from e
        if "timeout" in s or "timed out" in s:
            raise LLMTimeoutError(str(e)) from e
        if "429" in s or "rate limit" in s or "too many requests" in s:
            raise LLMRateLimitError(str(e)) from e
        raise LLMCallError(str(e)) from e

    @staticmethod
    def _build_kwargs(system: str, user: str, history: Optional[List[dict]],
                      json_mode: bool, stream: bool) -> tuple:
        """构造 create() 参数；json_mode 不被支持时返回 (kwargs, False) 供调用方去参重试"""
        msgs = [{"role": "system", "content": system}] + (history or []) + \
               [{"role": "user", "content": user}]
        kwargs = dict(
            model=config.LLM_MODEL,
            messages=msgs,
            temperature=config.LLM_TEMPERATURE,
            top_p=config.LLM_TOP_P,
            max_tokens=config.LLM_MAX_TOKENS,
            extra_body={"thinking": {"type": "disabled"}},
            stream=stream,
        )
        if json_mode:
            kwargs["response_format"] = {"type": "json_object"}
        return kwargs, True

    def _create(self, kwargs: dict):
        return self._get_openai_client().chat.completions.create(**kwargs)

    @staticmethod
    def _record_usage(resp, prompt_text: str, completion_text: str = "") -> None:
        """【P1-2】回填token用量到当前Profiler（usage缺失时按字符估算，中文≈1.6字符/token）"""
        try:
            from multi_agents import performance as _perf
            p = _perf.current()
            if p is None:
                return
            u = getattr(resp, "usage", None)
            if u is not None and getattr(u, "prompt_tokens", None) is not None:
                p.add_llm_usage(u.prompt_tokens or 0, getattr(u, "completion_tokens", 0) or 0)
            else:
                est_p = int(len(prompt_text) / 1.6) + 1
                est_c = int(len(completion_text) / 1.6) + 1
                p.add_llm_usage(est_p, est_c)
        except Exception:
            pass

    def _chat_stream_raw(self, system: str, user: str, history: Optional[List[dict]],
                         stream_callback, json_mode: bool = False) -> str:
        """流式调用：逐delta回调 + 累积完整文本。异常时自动降级为非流式（兜底）。"""
        kwargs, _ = self._build_kwargs(system, user, history, json_mode, stream=True)
        kwargs["stream_options"] = {"include_usage": True}  # 【P1-2】最后一个chunk携带usage
        try:
            try:
                resp = self._create(kwargs)
            except Exception as e:
                # 部分兼容服务商不支持 stream_options → 去掉重试一次
                if "stream_options" in str(e).lower() or "usage" in str(e).lower():
                    kwargs.pop("stream_options")
                    resp = self._create(kwargs)
                else:
                    raise
            parts: List[str] = []
            for chunk in resp:
                usage = getattr(chunk, "usage", None)  # stream末chunk的usage
                if usage is not None and getattr(usage, "prompt_tokens", None) is not None:
                    self._stream_usage = (usage.prompt_tokens or 0, usage.completion_tokens or 0)
                try:
                    delta = chunk.choices[0].delta.content if chunk.choices and chunk.choices[0].delta else None
                except (IndexError, AttributeError):
                    delta = None
                if delta:
                    parts.append(delta)
                    try:
                        stream_callback(delta)
                    except Exception:
                        pass  # 回调异常绝不影响生成主流程
            text = "".join(parts)
            if text.strip():
                su = getattr(self, "_stream_usage", None)
                if su:
                    self._record_usage_estimate(su[0], su[1])
                else:
                    self._record_usage(None, system + user, text)
                self._stream_usage = None
                return text
            raise RuntimeError("流式返回内容为空")
        except Exception:
            # 兜底兼容：流式不可用/失败 → 自动降级为一次性完整返回（原有逻辑）。
            # 注意：降级后 _chat_raw 的类型化异常会自然向上传播，此处不吞。
            return self._chat_raw(system, user, history, json_mode=json_mode)

    def _record_usage_estimate(self, prompt_tokens: int, completion_tokens: int) -> None:
        try:
            from multi_agents import performance as _perf
            p = _perf.current()
            if p is not None:
                p.add_llm_usage(prompt_tokens, completion_tokens)
        except Exception:
            pass

    def _chat_raw(self, system: str, user: str, history: Optional[List[dict]] = None,
                  json_mode: bool = False) -> str:
        try:
            kwargs, _ = self._build_kwargs(system, user, history, json_mode, stream=False)
            try:
                resp = self._create(kwargs)
            except Exception as e:
                # json_mode 兜底：部分OpenAI兼容服务商不支持 response_format 参数 → 去掉后重试一次
                if json_mode and "response_format" in kwargs:
                    s = str(e).lower()
                    if "response_format" in s or "json_object" in s or "400" in s or "unknown" in s:
                        kwargs.pop("response_format")
                        resp = self._create(kwargs)
                    else:
                        raise
                else:
                    raise
            content = resp.choices[0].message.content or ""
            self._record_usage(resp, system + user, content)
            return content
        except LLMError:
            raise  # 已分类的异常直接透传（流式降级路径二次进入时避免重复包装）
        except Exception as e:
            # 异常分类（唯一分类点）：上层按类型转用户可读提示，绝不透出堆栈
            self._classify_and_raise(e)

    @staticmethod
    def _config_notice() -> str:
        # 旧版字符串标记（仅供 chat_safe 兼容路径），异常协议下配置缺失抛 LLMConfigError
        return ("[未配置LLM_API_KEY] 合同审查需要外接大模型（DeepSeek）驱动。"
                "请在项目根目录复制 .env.example 为 .env 并填入 LLM_API_KEY 后重启服务。"
                f"当前配置：base_url={config.LLM_BASE_URL}，model={config.LLM_MODEL}。")


_llm: Optional[LLMClient] = None


def get_llm() -> LLMClient:
    global _llm
    if _llm is None:
        _llm = LLMClient()
    return _llm
