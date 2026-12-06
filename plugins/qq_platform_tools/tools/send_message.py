from langchain_core.tools	import tool

from pydantic	import BaseModel, Field, model_validator

from miaoli_qq_channel.utils			import allow_send, easier_send
from miaoli_qq_channel.consts			import PLUGIN_CONFIG
from miaoli_qq_channel.core.delivery	import burst_gap
from miaoli_bot.api				import get_ncatbot_api, get_thread_id, store_recall
from miaoli_bot.consts			import GROUP_PREFIX, PRIVATE_PREFIX

from ..models	import (
	AtMessage,
	FileMessage,
	ImageMessage,
	Messages,
	RecordMessage,
	TextMessage,
	VideoMessage,
	ReplyMessage as Reply,
)

from typing	import Literal, Self

import asyncio


Mode	= Literal["group", "private"]

SAME_THREAD_TEXT = (
	"[拒绝发送：这是当前会话的纯文本回复 直接作为最终回复返回就行 最终回复会自动按空行分条发送；"
	"send_message_to_qq 只用来发往别的会话 或者发图片/表情/@ 这类最终回复表达不了的内容]"
)


def thread_id_of_send(mode: Mode, chat_id: str) -> str:
	
	"""发送目标 → 会话标识 跟主包的 thread_id 拼法一致"""
	
	prefix = GROUP_PREFIX if mode == "group" else PRIVATE_PREFIX
	
	return f"{prefix}{chat_id}"


class ToolSchema(BaseModel):
	
	chat_id	: str		= Field(..., description="接收方ID")
	mode	: Mode		= Field(..., description="group 发往群聊 private 发往私聊")
	messages: Messages	= Field(..., description="要发送到QQ的消息数组", min_length=1)
	
	@model_validator(mode="after")
	def check_message(self) -> Self:
		
		"""检查消息数量与正确性喵"""
		
		# 先给所有消息分类
		text	= [message for message in self.messages if isinstance(message, TextMessage)]
		at		= [message for message in self.messages if isinstance(message, AtMessage)]
		reply	= [message for message in self.messages if isinstance(message, Reply)]
		image	= [message for message in self.messages if isinstance(message, ImageMessage)]
		file	= [message for message in self.messages if isinstance(message, FileMessage)]
		video	= [message for message in self.messages if isinstance(message, VideoMessage)]
		record	= [message for message in self.messages if isinstance(message, RecordMessage)]
		
		# 检查多媒体数量 注意图片是可以发很多张的
		if (media_count := len([*file, *video, *record])) > 1:
			raise ValueError(f"file/video/record 最多只能存在一条，接收到 {media_count} 条")
		
		# 检查图片数量
		if (image_count := len(image)) > 20:
			raise ValueError(f"image 最多 20 张，接收到 {image_count} 张")
		
		# 检查 reply 数量
		if (reply_count := len(reply)) > 1:
			raise ValueError(f"reply 最多 1 条， 接收到 {reply_count} 条")
		
		# 检查冲突消息
		if [*text, *at, *reply, *image] and [*file, *video, *record]:
			raise ValueError("text/at/reply/image 不可跟 file/video/record 同时发送")
		
		return self


@tool(args_schema=ToolSchema)
async def send_message_to_qq(chat_id: str, mode: Mode, messages: Messages) -> str:

	"""
	发送一条信息到 QQ

	messages 字段说明
	reply 最多 1 条
	image 最多 20 条，可以与 text/at/reply 同时存在
	video/file/record 最多 1 条，不能跟 text/at/reply/image 同时存在
	"""
	
	# 同一会话的纯文本必须走最终回复 否则分条、发送限流与状态机全被绕过去
	if all(isinstance(message, TextMessage) for message in messages):
		if get_thread_id() == thread_id_of_send(mode, chat_id):
			return SAME_THREAD_TEXT
	
	channel_config = store_recall(PLUGIN_CONFIG)
	if channel_config is not None:
		budget = channel_config.send_budget
		if budget.enable and not allow_send(get_thread_id(), "messages", budget.max_messages):
			return "[本轮发送次数已用完 把剩下的话放进最终回复 别再调发送工具]"
	
	# 只发一段纯文本时按空行分条 跟最终回复一个节奏 不然模型把整段话塞成一条大消息
	if len(messages) == 1 and isinstance(messages[0], TextMessage):
		pieces = [piece.strip() for piece in messages[0].text.split("\n\n") if piece.strip()]
		if len(pieces) > 1:
			return await send_pieces(mode, chat_id, pieces, channel_config)
	
	ob11_messages = [message.to_ob11() for message in messages]
	
	try:
	
		send_result = await easier_send(
			mode			= mode,
			chat_id			= chat_id,
			ob11_message	= ob11_messages,
			ncatbot_api		= get_ncatbot_api(),
		)
	
	except Exception as e:
		return f"[发送失败: {type(e).__name__}: {e}]"

	return send_result.model_dump_json()


async def send_pieces(mode: Mode, chat_id: str, pieces: list[str], channel_config: object) -> str:
	
	"""逐条发一串纯文本 条间按渠道的分条停顿等一等"""
	
	sent = 0
	for index, piece in enumerate(pieces):
		if index and channel_config is not None:
			await asyncio.sleep(burst_gap(channel_config))
		
		try:
			await easier_send(
				mode			= mode,
				chat_id			= chat_id,
				ob11_message	= [{"type": "text", "data": {"text": piece}}],
				ncatbot_api		= get_ncatbot_api(),
			)
		
		except Exception as e:
			return f"[已发送 {sent} 条，分条发送中止: {type(e).__name__}: {e}]"
		
		sent += 1
	
	return f"[已分 {sent} 条发送]"
