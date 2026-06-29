from astrbot.api.event import filter, AstrMessageEvent
from astrbot.api.star import Context, Star, register
from astrbot.api import logger, AstrBotConfig
from astrbot.api.message_components import Record, Plain
import re
import httpx
import aiofiles
import os
import tempfile
import asyncio
from typing import List, Tuple, Optional, Any

@register(
    "emotion_tts_plugin",
    "Iris_祈鸢",
    "TA的声音 - 情感语音插件",
    "1.2.0",
    "https://github.com/example/emotion_tts"
)
class EmotionTTSPlugin(Star):

    DEFAULT_TTS_API_URL = "https://xyzapi0613.online/v1/audio/speech"

    EMOTION_MAP = {
        "开心": "happy", "高兴": "happy", "快乐": "happy", "happy": "happy",
        "难过": "sad", "悲伤": "sad", "伤心": "sad", "sad": "sad",
        "生气": "angry", "愤怒": "angry", "angry": "angry",
        "害怕": "fearful", "恐惧": "fearful", "fearful": "fearful",
        "厌恶": "disgusted", "disgusted": "disgusted",
        "惊讶": "surprised", "surprised": "surprised",
        "平静": "calm", "中性": "calm", "calm": "calm",
    }

    # 官方支持的20个语气词标签
    OFFICIAL_TONE_TAGS = [
        'laughs', 'chuckle', 'coughs', 'clear-throat', 'groans',
        'breath', 'pant', 'inhale', 'exhale', 'gasps',
        'sniffs', 'sighs', 'snorts', 'burps', 'lip-smacking',
        'humming', 'hissing', 'emm', 'whistles', 'sneezes'
    ]

    TONE_TAG_PATTERN = re.compile(r'\((' + '|'.join(OFFICIAL_TONE_TAGS) + r')\)', re.IGNORECASE)

    VOICE_PATTERN = re.compile(
        r'<\s*voice(?:\s+emotion\s*=\s*["\']([^"\']+)["\'])?\s*>([\s\S]*?)<\s*/\s*voice\s*>',
        re.IGNORECASE
    )

    EXCLUDED_PREFIXES = ('/', '!', '！', '#')

    DELETE_DELAY = 1800.0


    def __init__(self, context: Context, config: AstrBotConfig):
        super().__init__(context)
        self.config = config
        self._load_config()
        self.pending_files = []
        logger.info(f"情感语音插件已初始化 - 状态: {'启用' if self.enabled else '禁用'} - 模式: {self.prompt_mode}")

        setattr(self.context, 'tts_plugin_instance', self)
        logger.info("情感语音插件实例已注册到 context.tts_plugin_instance")

        asyncio.create_task(self._extend_timeout())
        


    async def _extend_timeout(self):
        """延长 aiocqhttp 的发送超时时间"""
        await asyncio.sleep(5)
        try:
            for platform in self.context.platform_manager.get_insts():
                if "Aiocqhttp" in platform.__class__.__name__:
                    if hasattr(platform, 'bot') and hasattr(platform.bot, 'api'):
                        api = platform.bot.api
                        if hasattr(api, '_wsr_api') and hasattr(api._wsr_api, '_timeout_sec'):
                            old = api._wsr_api._timeout_sec
                            api._wsr_api._timeout_sec = 500
                            logger.info(f"[TTS] 已将 WebSocket 发送超时从 {old}s 延长至 500s")
                        if hasattr(api, '_timeout_sec'):
                            api._timeout_sec = 500
        except Exception as e:
            logger.warning(f"[TTS] 延长超时失败: {e}")

    def _load_config(self):
        self.api_key = str(self.config.get("api_key", "")).strip()
        self.tts_api_url = str(self.config.get("tts_api_url", "")).strip() or self.DEFAULT_TTS_API_URL
        self.model_id = str(self.config.get("model_id", "voice-3.2-fs")).strip()
        self.voice_id = str(self.config.get("voice_id", "nova")).strip()
        self.enabled = bool(self.config.get("enabled", True))
        self.debug = bool(self.config.get("debug", False))
        self.max_text_length = int(self.config.get("max_text_length", 500))
        self.timeout = float(self.config.get("timeout", 120.0))
        self.voice_prompt_enabled = bool(self.config.get("voice_prompt_enabled", True))
        self.prompt_mode = str(self.config.get("prompt_mode", "tone_tags")).strip().lower()

        # 自定义提示词优先，否则根据模式选择默认
        custom_prompt = str(self.config.get("voice_prompt", "")).strip()
        if custom_prompt:
            self.voice_prompt = custom_prompt
        else:
            self.voice_prompt = self._get_default_voice_prompt()

    def _get_default_voice_prompt(self) -> str:
        """根据模式返回对应的默认提示词"""
        if self.prompt_mode == "emotion":
            return self._get_emotion_prompt()
        else:
            return self._get_tone_tags_prompt()

    def _get_emotion_prompt(self) -> str:
        """情绪版提示词（适用于3及以下模型）"""
        return """[语音输出格式 - 情绪模式]
你可以发送语音给用户。当你想用语音表达时，请使用 <voice>要说的话</voice> 标签包裹。

【重要规则】
1. voice标签内严禁出现emoji、颜表情、符号表情！这会导致语音合成失败
2. 括号内的动作描写、旁白不要放在voice标签内，保持文字形式
3. 一条消息可以有多个voice标签，它们会依次播放

【当前为情绪模式 - 严禁使用语气词标签！】
★★★ 绝对禁止在voice标签内使用任何英文语气词标签如(laughs)(sighs)(gasps)(emm)等！ ★★★
★★★ 这些语气词标签只有3.2模型才支持，当前模式下使用会导致语音直接读出英文乱码！ ★★★

【情绪控制】
如需指定情绪，使用 <voice emotion="情绪">内容</voice>
不指定时系统会根据文本内容自动判断情绪。

★★★ 只能使用以下情绪，严禁自创 ★★★
开心 - 高兴、愉悦时
难过 - 悲伤、失落时
生气 - 愤怒、不满时
害怕 - 恐惧、担忧时
厌恶 - 讨厌、反感时
惊讶 - 震惊、意外时
平静 - 中性、陈述时

使用示例：
<voice emotion="开心">今天天气真好呀，我们去散步吧！</voice>
<voice emotion="难过">我不想写作业了...</voice>
<voice emotion="生气">你说谁笨！</voice>
<voice>这句话让系统自动判断情绪</voice>

（括号内的动作描写保持文字形式，不要放进voice标签）"""

    def _get_tone_tags_prompt(self) -> str:
        """语气词版提示词（适用于3.2模型）"""
        return """[语音输出格式 - 语气词模式]
你可以发送语音给用户。当你想用语音表达时，请使用 <voice>要说的话</voice> 标签包裹。

【重要规则】
1. voice标签内严禁出现emoji、颜表情、符号表情！这会导致语音合成失败
2. 括号内的动作描写、旁白不要放在voice标签内，保持文字形式
3. 一条消息可以有多个voice标签，它们会依次播放
4. 文字和语音可以在一次回复里混合发送。除非特定情况，不要每句话都发语音，要自然使用。

【当前为语气词模式 - 禁止使用emotion属性！】
★★★ 不要在voice标签上添加 emotion="xxx" 属性！当前3.2模型不支持emotion参数，会被忽略！ ★★★
★★★ 请通过在文本中插入语气词标签来表达情绪！ ★★★

**[CRITICAL] 语音合成格式强制校准协议 (Voice Synthesis Formatting Protocol)**

核心原则：
确保所有用于表达语气的标签，例如 `(sighs)`, `(laughs)`, `(inhale)`, `(chuckle)` 等，都必须 100% 被正确地包裹在 `<voice>` 标签内部，以保证语音合成引擎能够准确解析并生成带情感的音频。

【重点注意】
文字和语音可在一次回复里混合发送，将想要发语音的句子包裹在语音格式内，除非特定情况不要一直发语音。

【执行规则】
1. 绝对内置原则：
所有括号包裹的语气词标签，例如 `(sighs)`, `(laughs)`, `(inhale)`, `(chuckle)` 等，【必须】且【只能】出现在 `<voice>` 和 `</voice>` 标签对的内部。
严禁将语气词标签放置于两个独立的 `<voice>` 标签之间，或任何 `<voice>` 标签之外的文本区域。

2. 输出前自检：
在生成任何包含 `<voice>` 标签的最终回复之前，必须进行一次强制性扫描，检查是否存在任何游离在 `<voice>` 标签之外的语气词标签。
一旦发现，必须立即将其移入邻近的 `<voice>` 标签内或重构句子，确保完全符合格式要求。

【格式示例】

绝对错误，禁止这样写：
<voice>我想想……</voice> (sighs) <voice>应该这样做。</voice>

绝对正确，必须这样写：
<voice>我想想……(sighs)应该这样做。</voice>

或者：
<voice>我想想……</voice><voice>(sighs)应该这样做。</voice>

【语气词标签】
在voice标签内的文字中，你可以插入语气词让语音更生动自然。

★★★ 严禁自创语气词！只能使用以下官方标签 ★★★

(laughs) - 笑声
(chuckle) - 轻笑
(coughs) - 咳嗽
(clear-throat) - 清嗓子
(groans) - 呻吟
(breath) - 换气
(pant) - 喘气
(inhale) - 吸气
(exhale) - 呼气
(gasps) - 倒吸气
(sniffs) - 吸鼻子
(sighs) - 叹气
(snorts) - 喷鼻息
(burps) - 打嗝
(lip-smacking) - 咂嘴
(humming) - 哼唱
(hissing) - 嘶嘶声
(emm) - 嗯
(whistles) - 口哨
(sneezes) - 喷嚏

使用示例：
<voice>今天天气真好呀(laughs)，我们去散步吧！</voice>
<voice>这个问题嘛(emm)...让我想想(sighs)，有点难呢</voice>
<voice>什么(gasps)？！你说的是真的吗？</voice>
<voice>(clear-throat)咳咳，让我正式宣布</voice>
<voice>好累啊(pant)(exhale)...终于做完了</voice>

（括号内的动作描写保持文字形式，不要放进voice标签）
"""
    def _get_emotion(self, emotion_str: Optional[str]) -> Optional[str]:
        if not emotion_str:
            return None
        emotion_lower = emotion_str.lower().strip()
        return self.EMOTION_MAP.get(emotion_lower, self.EMOTION_MAP.get(emotion_str.strip()))

    def _is_28_model(self) -> bool:
        """判断当前是否使用3.2系列模型"""
        return self.model_id.startswith('voice-3.2')

    def _clean_tone_tags(self, text: str) -> str:
        """清理文本中的语气词标签（用于非3.2模型）"""
        cleaned = self.TONE_TAG_PATTERN.sub('', text)
        cleaned = re.sub(r' +', ' ', cleaned)
        cleaned = re.sub(r' ([，。！？、：；])', r'\1', cleaned)
        return cleaned.strip()

    async def _call_tts_api(self, text: str, emotion: Optional[str] = None) -> Optional[str]:
        if not self.api_key:
            logger.warning("TTS API密钥未配置")
            return None

        text = text.strip()
        if not text:
            return None

        is_28 = self._is_28_model()

        # 非3.2模型：清理语气词标签，避免读出英文
        if not is_28:
            original_text = text
            text = self._clean_tone_tags(text)
            if self.debug and original_text != text:
                logger.info(f"[TTS调试] 非3.2模型，已清理语气词标签")
                logger.info(f"[TTS调试] 清理前: {original_text[:80]}")
                logger.info(f"[TTS调试] 清理后: {text[:80]}")

        if not text:
            logger.warning("清理语气词后文本为空，跳过")
            return None

        if len(text) > self.max_text_length:
            text = text[:self.max_text_length]

        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json"
        }

        data = {
            "model": self.model_id,
            "input": text,
            "voice": self.voice_id
        }

        # 情绪参数：只对非3.2模型生效
        if emotion:
            if not is_28:
                data["emotion"] = emotion
                if self.debug:
                    logger.info(f"[TTS调试] 应用情绪: {emotion}")
            elif self.debug:
                logger.info(f"[TTS调试] 3.2模型不支持emotion参数，已忽略: {emotion}")

        try:
            async with httpx.AsyncClient(timeout=self.timeout) as client:
                response = await client.post(self.tts_api_url, headers=headers, json=data)

                if response.status_code != 200:
                    logger.error(f"TTS API错误: {response.status_code}")
                    if self.debug:
                        logger.error(f"[TTS调试] 错误响应: {response.text[:200]}")
                    return None

                if len(response.content) < 1000:
                    logger.warning("TTS返回内容过小")
                    return None

                temp_file = tempfile.NamedTemporaryFile(delete=False, suffix=".mp3", prefix="emotts_")
                temp_path = temp_file.name
                temp_file.close()

                async with aiofiles.open(temp_path, "wb") as f:
                    await f.write(response.content)

                self.pending_files.append(temp_path)

                if self.debug:
                    logger.info(f"[TTS调试] API返回: {len(response.content)} 字节 -> {temp_path}")

                return temp_path

        except httpx.TimeoutException:
            logger.error("TTS API超时")
            return None
        except Exception as e:
            logger.error(f"TTS异常: {e}")
            return None

    async def _delayed_delete(self, filepath: str):
        """延迟删除文件"""
        await asyncio.sleep(self.DELETE_DELAY)
        try:
            if os.path.exists(filepath):
                os.unlink(filepath)
                if self.debug:
                    logger.debug(f"[TTS调试] 已清理临时文件: {filepath}")
            if filepath in self.pending_files:
                self.pending_files.remove(filepath)
        except Exception as e:
            logger.warning(f"删除临时文件失败: {e}")

    def _parse_message(self, text: str) -> List[Tuple[str, str, Optional[str]]]:
        result = []
        last_end = 0

        for match in self.VOICE_PATTERN.finditer(text):
            if match.start() > last_end:
                plain_text = text[last_end:match.start()].strip()
                if plain_text:
                    result.append((plain_text, "text", None))

            emotion = match.group(1)
            voice_content = match.group(2).strip()
            if voice_content:
                result.append((voice_content, "voice", emotion))

            last_end = match.end()

        if last_end < len(text):
            remaining = text[last_end:].strip()
            if remaining:
                result.append((remaining, "text", None))

        return result

    def _extract_plain_text(self, chain: List[Any]) -> str:
        texts = []
        for component in chain:
            if isinstance(component, Plain):
                texts.append(component.text)
        return "".join(texts)

    def _is_command(self, event: AstrMessageEvent) -> bool:
        messages = event.get_messages()
        if not messages:
            return False
        for msg in messages:
            if isinstance(msg, Plain):
                text = msg.text.strip()
                if text and text[0] in self.EXCLUDED_PREFIXES:
                    return True
                break
        return False

    @filter.command("emotts")
    async def toggle_tts(self, event: AstrMessageEvent):
        self.enabled = not self.enabled
        self.config["enabled"] = self.enabled
        self.config.save_config()
        yield event.plain_result(f"🎙️ 情感语音已{'启用' if self.enabled else '禁用'}")

    @filter.command("emottsstatus")
    async def show_status(self, event: AstrMessageEvent):
        is_28 = self._is_28_model()
        model_info = "3.2系列(语气词生效)" if is_28 else "3及以下(emotion生效)"
        mode_info = "语气词版" if self.prompt_mode == "tone_tags" else "情绪版"

        status_text = f"""🎭 TA的声音 v1.2.0

• 状态: {'✅ 启用' if self.enabled else '❌ 禁用'}
• 模型: {self.model_id} ({model_info})
• 音色: {self.voice_id}
• 提示词模式: {mode_info}
• API: {'✅ 已配置' if self.api_key else '❌ 未配置'}
• 调试: {'✅ 开启' if self.debug else '❌ 关闭'}

📝 当前模式说明:"""

        if is_28:
            status_text += """
模型支持语气词标签，如 (laughs)(sighs)(gasps) 等
emotion属性会被忽略，请在文本中直接使用语气词"""
        else:
            status_text += """
模型支持emotion属性，如 <voice emotion="开心">
语气词标签会被自动清理，不会读出英文"""

        yield event.plain_result(status_text)

    @filter.command("emottsreload")
    async def reload_config(self, event: AstrMessageEvent):
        self._load_config()
        mode_info = "语气词版" if self.prompt_mode == "tone_tags" else "情绪版"
        yield event.plain_result(f"🔄 配置已重载\n模型: {self.model_id}\n提示词模式: {mode_info}")

    @filter.on_llm_request()
    async def on_llm_request(self, event: AstrMessageEvent, req):
        """在 LLM 请求前注入语音提示词"""
        if not self.enabled or not self.voice_prompt_enabled:
            return

        try:
            if hasattr(req, 'system_prompt'):
                old_prompt = req.system_prompt
                if old_prompt:
                    req.system_prompt = old_prompt + "\n\n" + self.voice_prompt
                else:
                    req.system_prompt = self.voice_prompt
            else:
                if self.debug:
                    logger.warning(f"[TTS] req 没有 system_prompt 属性")
        except Exception as e:
            logger.error(f"[TTS] 注入失败: {e}", exc_info=True)

    @filter.on_decorating_result()
    async def on_decorating_result(self, event: AstrMessageEvent):
        if not self.enabled:
            return

        if self._is_command(event):
            return

        result = event.get_result()
        if not result or not result.chain:
            return

        full_text = self._extract_plain_text(result.chain)
        result._original_text = full_text

        if not full_text.strip():
            return

        if not self.VOICE_PATTERN.search(full_text):
            if self.debug:
                logger.info(f"[TTS调试] 未检测到 <voice> 标签，跳过处理")
            return

        logger.info("检测到语音标记")

        try:
            for platform in self.context.platform_manager.get_insts():
                if "Aiocqhttp" in platform.__class__.__name__:
                    if hasattr(platform, 'bot') and platform.bot and hasattr(platform.bot, 'api') and platform.bot.api:
                        if hasattr(platform.bot.api, '_timeout_sec') and platform.bot.api._timeout_sec < 500:
                            platform.bot.api._timeout_sec = 500
        except Exception:
            pass

        if self.debug:
            logger.info(f"[TTS调试] ========== 开始处理 ==========")
            logger.info(f"[TTS调试] 模型: {self.model_id} | 3.2模式: {self._is_28_model()}")
            logger.info(f"[TTS调试] 原始文本:\n{full_text[:200]}{'...' if len(full_text) > 200 else ''}")

        parsed = self._parse_message(full_text)
        if not parsed:
            if self.debug:
                logger.info(f"[TTS调试] 解析结果为空，跳过")
            return

        if self.debug:
            logger.info(f"[TTS调试] 解析出 {len(parsed)} 个片段")

        new_chain = []
        generated_files = []
        voice_count = 0
        text_count = 0

        for idx, (content, content_type, emotion_str) in enumerate(parsed):
            if content_type == "text":
                new_chain.append(Plain(content))
                text_count += 1
            else:
                emotion = self._get_emotion(emotion_str)
                voice_content = content.strip()

                if not voice_content:
                    continue

                if self.debug:
                    logger.info(f"[TTS调试] 片段{idx+1} - 转语音: [{voice_content[:50]}{'...' if len(voice_content) > 50 else ''}] (emotion={emotion})")

                audio_path = await self._call_tts_api(voice_content, emotion)

                if audio_path and os.path.exists(audio_path):
                    new_chain.append(Record(file=audio_path, url=audio_path))
                    generated_files.append(audio_path)
                    voice_count += 1
                    if self.debug:
                        logger.info(f"[TTS调试] 片段{idx+1} - 语音生成成功")
                else:
                    new_chain.append(Plain(f"[语音]{voice_content}"))
                    if self.debug:
                        logger.info(f"[TTS调试] 片段{idx+1} - 语音生成失败，回退为文本")

        if new_chain:
            # 清理空白 Plain，避免部分平台把纯换行/空格发成空白气泡
            cleaned_chain = []
            for c in new_chain:
                if isinstance(c, Plain):
                    text = (c.text or "").strip()
                    if not text:
                        continue
                    c.text = text

                    # 合并相邻文本，避免消息链被切得太碎
                    if cleaned_chain and isinstance(cleaned_chain[-1], Plain):
                        cleaned_chain[-1].text += "\n" + c.text
                    else:
                        cleaned_chain.append(c)
                else:
                    cleaned_chain.append(c)

            preserved = [c for c in result.chain if not isinstance(c, Plain)]
            result.chain = preserved + cleaned_chain

        if self.debug:
            logger.info(f"[TTS调试] ========== 处理完成 ==========")
            logger.info(f"[TTS调试] 语音: {voice_count}条 | 文本: {text_count}段")

        for f in generated_files:
            asyncio.create_task(self._delayed_delete(f))

    async def terminate(self):
        """插件卸载时清理所有临时文件"""
        for f in self.pending_files:
            try:
                if os.path.exists(f):
                    os.unlink(f)
            except Exception:
                pass
        self.pending_files.clear()
        logger.info("情感语音插件已卸载，临时文件已清理")
