from langgraph.runtime	import Runtime

from miaoli_bot.api		import store_recall
from miaoli_bot.models	import GraphRuntimeContext, GraphState

from ..consts	import PLUGIN_CONTEXT
from ..models	import PluginConfig

from pathlib	import Path
from typing		import Any, Dict


async def inject_doc(state: GraphState, runtime: Runtime[GraphRuntimeContext]) -> Dict[str, Any]:
	
	"""注入表情包使用提示文档"""
	
	doc_config = PluginConfig.model_validate(store_recall(PLUGIN_CONTEXT).config).help_doc
	
	return {"prompts": {"meme-helper": Path(doc_config.path).read_text(encoding=doc_config.encoding)}}
