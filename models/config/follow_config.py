from pydantic	import BaseModel, Field


class FollowConfig(BaseModel):
	
	"""跟随模式：模型调开窗工具之后的一段时间里 该会话的消息跳过缓冲默认静默/随机策略
	
	窗口由模型自己开和关（工具开窗） 跟随期间每批消息按 opening probability 决定接不接话
	跟随有自己的一套限流与时长 和 social 的普通提交策略分开
	"""
	
	enable				: bool	= Field(default=False, description="是否启用跟随；关闭后模型没有开窗工具 只能被叫或随机开窗")
	duration_minutes	: int	= Field(default=10, description="一次跟随最长持续（分钟）的上限；实际时长由模型调开窗工具时指定", ge=1, le=240)
	merge_quiet_seconds	: float	= Field(default=10.0, description="跟随中消息要安静这么久才合并提交（秒）；连发的一串消息会并成一窗", ge=0, le=120)
	default_probability	: float	= Field(default=0.75, description="开窗工具没给 probability 时用的接话概率", ge=0, le=1)
	min_interval_seconds: float	= Field(default=3.0, description="跟随中两次提交的最小间隔（秒）", ge=0, le=600)
	reply_cooldown_seconds: float	= Field(default=60.0, description="跟随中每两次回复之间的冷却（秒）；只对跟随开窗生效 0 表示不冷却", ge=0, le=600)
	max_submit_per_minute		: int	= Field(default=2, description="跟随中每分钟最多提交几次", ge=1, le=60)
	max_submit_per_hour			: int	= Field(default=30, description="跟随中每小时最多提交几次", ge=1, le=600)
