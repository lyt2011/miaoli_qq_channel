from langchain_core.tools	import tool

from ncatbot.types	import Image, MessageArray

from pydantic	import BaseModel, Field

from miaoli_qq_channel.utils	import allow_send, easier_send
from miaoli_qq_channel.consts	import PLUGIN_CONFIG as CHANNEL_PLUGIN_CONFIG
from miaoli_bot.api				import get_ncatbot_api, get_thread_id, store_recall

from ..core		import MemeSqlite
from ..consts	import PLUGIN_CONTEXT
from ..models	import PluginConfig
from ..utils	import normalize_meme_hash

from typing	import Dict, Any, Literal


Mode = Literal["group", "private"]


class ToolSchema(BaseModel):
	hash	: str	= Field(..., description="表情包的 hash")
	chat_id	: str	= Field(..., description="接收方ID")
	mode	: Mode	= Field(..., description="group 发往群聊 private 发往私聊")


@tool(args_schema=ToolSchema)
async def send_meme_to_qq(
	hash	: str,
	chat_id	: str,
	mode	: Mode,
) -> Dict[str, Any]:
	
	"""
	发送一个**已归档的**表情包到 QQ
	
	mode 的值决定了 chat_id 的用途
	group: chat_id 作为群聊ID，将信息发送到 chat_id 对应的群聊
	private: chat_id 作为用户QQ号，将信息以私聊的方式发送到 chat_id 对应的用户
	"""
		
	channel_config = store_recall(CHANNEL_PLUGIN_CONFIG)
	if channel_config is not None:
		budget = channel_config.send_budget
		if budget.enable and not allow_send(get_thread_id(), "memes", budget.max_memes):
			return {"status": False, "message": "[本轮表情包次数已用完 把想说的放进最终回复]"}
	
	try:
	
		# 模型偶尔会漏前导 0 或写成大写 两个都试一遍
		candidates = []
		for candidate in (hash, normalize_meme_hash(hash)):
			if candidate and candidate not in candidates:
				candidates.append(candidate)
		
		async with MemeSqlite(PluginConfig.model_validate(store_recall(PLUGIN_CONTEXT).config).database.path) as meme_sqlite:
			
			matched = ""
			for candidate in candidates:
				if await meme_sqlite.has_hash(candidate):
					matched = candidate
					break
			
			if not matched:
				return {"status": False, "message": f"找不到 hash 为 {hash} 的表情包"}
			
			meme_info	= await meme_sqlite.fetch_meme_by_hash(matched)
			base64_data	= meme_info["base64"].decode()
		
		send_result = await easier_send(
			mode			= mode,
			chat_id			= chat_id,
			ob11_message	= MessageArray([Image(file=f"base64://{base64_data}", sub_type=1)]).to_list(),
			ncatbot_api		= get_ncatbot_api(),
		)
	
	except Exception as e:
		return {"status": False, "message": f"发送失败: {type(e).__name__}: {e}"}
	
	return {"status": True, "message": send_result.model_dump()}
