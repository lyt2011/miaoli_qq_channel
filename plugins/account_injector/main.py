from miaoli_plugin	import BasePlugin
from miaoli_bot.api		import get_handler_registry
from miaoli_bot.consts	import NORMAL, ON_AGENT_START

from .nodes	import inject_account


class AccountInjector(BasePlugin):
	
	"""把通道持有的账号配置注入提示词"""
	
	def __init__(self, *args, **kwargs) -> None:
		super().__init__(*args, **kwargs)
		
		self.undo_list = []
	
	async def onload(self) -> None:
		
		# 宿主没启用 什么都不做
		if not self.spec.enabled:
			return None
		
		# 账号配置由 miaoli_qq_channel 校验并写进共享容器 本插件只挂节点
		registry	= get_handler_registry()
		
		self.undo_list.append(registry.on(ON_AGENT_START, inject_account, priority=NORMAL))
	
	async def unload(self) -> None:
		
		for undo in self.undo_list:
			undo()
