from miaoli_bot.api		import register_tool
from miaoli_plugin		import BasePlugin

from .tools	import (
	download_qq_file,
	send_message_to_qq,
	delete_qq_message,
	query_qq_message,
	send_poke,
	transcribe_qq_voice,
	qq_channel_listen,
)


class QQPlatformTools(BasePlugin):
	
	"""QQ 平台工具"""
	
	def __init__(self, *args, **kwargs) -> None:
		super().__init__(*args, **kwargs)
		
		self.undo_list = []
	
	async def onload(self) -> None:
		
		# 宿主没启用 什么都不做
		if not self.spec.enabled:
			return None
		
		self.undo_list.append(register_tool(download_qq_file))
		self.undo_list.append(register_tool(send_message_to_qq))
		self.undo_list.append(register_tool(delete_qq_message))
		self.undo_list.append(register_tool(query_qq_message))
		self.undo_list.append(register_tool(send_poke))
		self.undo_list.append(register_tool(transcribe_qq_voice))
		self.undo_list.append(register_tool(qq_channel_listen))
	
	async def unload(self) -> None:
		
		for undo in self.undo_list:
			undo()
