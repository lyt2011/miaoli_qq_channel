from miaoli_plugin	import BasePlugin
from miaoli_bot.consts	import NORMAL, ON_AGENT_START
from miaoli_bot.api		import store_set, register_tool, get_handler_registry

from .nodes		import inject_doc, inject_memes
from .consts	import PLUGIN_CONTEXT, PLUGIN_MANIFEST
from .tools		import (
	archive_qq_meme,
	send_meme_to_qq,
	remove_qq_meme_by_hash,
)


class MemeOps(BasePlugin):
	
	def __init__(self, *args, **kwargs) -> None:
		super().__init__(*args, **kwargs)
		
		self.undo_list = []
	
	async def onload(self) -> None:
		
		# 宿主没启用 什么都不做
		if not self.ctx.enabled:
			return None
		
		self.undo_list.append(store_set(PLUGIN_CONTEXT, self.ctx))
		self.undo_list.append(store_set(PLUGIN_MANIFEST, self.manifest))
	
		handler_registry	= get_handler_registry()
		
		self.undo_list.append(register_tool(archive_qq_meme))
		self.undo_list.append(register_tool(send_meme_to_qq))
		self.undo_list.append(register_tool(remove_qq_meme_by_hash))
		
		self.undo_list.append(handler_registry.on(ON_AGENT_START, inject_doc, priority=NORMAL))
		self.undo_list.append(handler_registry.on(ON_AGENT_START, inject_memes, priority=NORMAL))

	async def unload(self) -> None:
		
		for undo in self.undo_list:
			undo()
