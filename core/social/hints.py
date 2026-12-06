from typing	import Dict, Optional


FOLLOW_SECTION = "qq-follow"

FOLLOW_TOOL_HINT = (
	"要不要继续跟这段聊天由你开窗决定：聊完一轮后如果话题还会继续、被点名或被追问，"
	"就调 qq_channel_listen 开一个跟随窗口；minutes 填 5~60（一般 15），"
	"probability 是窗口里每批消息接话的概率（重要/被追问 0.9~1，普通 0.75，不太想插话 0.4~0.6，0 表示只记录不接话）。"
	"不想聊了、对方道别或嫌你吵，就调 qq_channel_listen(off=true) 关掉。"
	"跟随中的普通消息先记进缓冲，按概率决定这一批接不接，没接的记录下次一起看到。"
)


def render_follow_hint(status: Optional[Dict[str, float]]) -> str:
	
	"""把当前跟随状态拼进每轮的开窗提示"""
	
	if status is None:
		return FOLLOW_TOOL_HINT + "当前没有跟随这段会话。"
	
	remaining	= status["remaining_minutes"]
	percent		= round(status["probability"] * 100)
	
	return FOLLOW_TOOL_HINT + f"当前正在跟随这段会话，剩余约 {remaining} 分钟，接话概率约 {percent}%。"
