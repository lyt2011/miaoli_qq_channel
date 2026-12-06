from langchain_core.tools	import tool

from miaoli_bot.api			import get_thread_id, store_recall

from miaoli_qq_channel.consts	import PLUGIN_CONFIG, SOCIAL_STORE

from typing	import Dict, Optional

import time


@tool
async def qq_channel_listen(
	minutes		: Optional[float] = None,
	probability	: Optional[float] = None,
	off			: bool = False,
) -> Dict[str, object]:
	
	"""开启、查看或关闭当前会话的跟随窗口。
	
	聊完一轮后如果这段对话还想继续，就开一个跟随窗口：
	窗口里这个会话的普通消息会先记进缓冲，再按 probability 决定这一批接不接话；
	没接话的记录下次一并看到。不想聊了、对方道别或嫌你吵，就关掉。
	
	minutes：跟随分钟数，1~240（一般 5~60，常用 15）；不填则只查询当前状态。
	probability：窗口里每批消息接话的概率 0~1，默认用渠道配置的 default_probability；
	重要、被点名、被追问给 0.9~1；普通闲聊 0.75；不太想插话 0.4~0.6；给 0 表示只记录不接话。
	off：传 true 直接关闭当前会话的跟随窗口。
	"""
	
	thread_id	= get_thread_id()
	config		= store_recall(PLUGIN_CONFIG, default=None)
	social		= store_recall(SOCIAL_STORE, default=None)
	
	if thread_id is None or config is None or social is None:
		return {"ok": False, "reason": "channel-not-ready"}
	
	return social.listen_command(thread_id, minutes, probability, off, time.monotonic(), config)
