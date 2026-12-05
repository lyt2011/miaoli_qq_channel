from miaoli_bot.api		import get_handler_registry, store_set
from miaoli_bot.consts	import NORMAL, ON_AGENT_END, ON_AGENT_START
from miaoli_plugin	import BasePlugin

from .consts	import PLUGIN_CONTEXT, PLUGIN_MANIFEST, STATE
from .nodes		import clear_poke, inject_poke


class PokeOps(BasePlugin):
	
	"""隔一阵给模型一条可选的戳一戳提示 让它偶尔主动戳一下正在聊的人"""
	
	def __init__(self, *args, **kwargs) -> None:
		super().__init__(*args, **kwargs)
		
		self.undo_list = []
	
	async def onload(self) -> None:
		
		# 宿主没启用 什么都不做
		if not self.ctx.enabled:
			return None
		
		self.undo_list.append(store_set(PLUGIN_CONTEXT, self.ctx))
		self.undo_list.append(store_set(PLUGIN_MANIFEST, self.manifest))
		
		self.undo_list.append(store_set(STATE, {}))
		self.undo_list.append(get_handler_registry().on(ON_AGENT_START, inject_poke, priority=NORMAL))
		self.undo_list.append(get_handler_registry().on(ON_AGENT_END, clear_poke, priority=NORMAL))
	
	async def unload(self) -> None:
		
		for undo in self.undo_list:
			undo()
