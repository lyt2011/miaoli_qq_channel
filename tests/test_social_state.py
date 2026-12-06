from pathlib	import Path

import sys


sys.path.insert(0, str(Path(__file__).parent))

from fakes	import FakeEvent, make_config, make_entry	# noqa: E402
from loader	import load_package							# noqa: E402


modules = load_package("social_under_test", {
	"policy"	: "core/social/policy.py",
	"state"		: "core/social/state.py",
})

state = modules["state"]
SocialStore = state.SocialStore
ChatState = state.ChatState
WakeReason = modules["policy"].WakeReason


def quiet_store(monkeypatch):
	monkeypatch.setattr(state.random, "uniform", lambda low, high: low)
	monkeypatch.setattr(state, "roll_chance", lambda chance: False)
	
	return SocialStore()


def test_addressed_message_pends_and_enters_chat_state(monkeypatch):
	store = quiet_store(monkeypatch)
	config = make_config()
	
	reason = store.on_message("group-1", make_entry(FakeEvent(at_me=True), addressed=True), config, now=100.0)
	session = store.session("group-1")
	
	assert reason is WakeReason.AT
	assert session.pending.reason is WakeReason.AT
	assert session.state is ChatState.ACTIVE
	assert store.decide("group-1", 100.0, config).reason is WakeReason.AT


def test_plain_message_stays_diving_when_chance_misses(monkeypatch):
	store = quiet_store(monkeypatch)
	config = make_config(chance=0.0)
	
	assert store.on_message("group-1", make_entry(FakeEvent(text="随便聊聊"), addressed=False), config, now=100.0) is None
	assert store.session("group-1").state is ChatState.DIVING
	assert store.decide("group-1", 200.0, config) is None


def test_chance_can_wake_diving_session(monkeypatch):
	store = quiet_store(monkeypatch)
	monkeypatch.setattr(state, "roll_chance", lambda chance: True)
	config = make_config(chance=1.0)
	
	reason = store.on_message("group-1", make_entry(FakeEvent(text="随便聊聊"), addressed=False), config, now=100.0)
	
	assert reason is WakeReason.CHANCE
	assert store.session("group-1").state is ChatState.DIVING


def test_active_session_does_not_follow_up_by_default(monkeypatch):
	store = quiet_store(monkeypatch)
	config = make_config()
	session = store.session("group-1")
	session.state = ChatState.ACTIVE
	session.last_message_at = 100.0
	session.last_reply_at = 100.0
	
	# 聊天中也不主动接话：普通消息不提交 只有被叫或随机概率才会开窗
	for now in (103.0, 109.0, 161.0, 600.0):
		assert store.decide("group-1", now, config) is None


def test_following_session_submits_without_quiet(monkeypatch):
	store = quiet_store(monkeypatch)
	monkeypatch.setattr(state, "roll_chance", lambda chance: True)
	config = make_config(enable_follow=True)
	store.set_follow("group-1", 10, 1.0, 100.0, config)
	store.session("group-1").last_message_at = 100.0
	store.session("group-1").last_reply_at = 100.0
	
	# 跟随不吃 quiet 和发言冷却：下个 tick 就判定为 FOLLOW
	assert store.decide("group-1", 100.5, config).reason is WakeReason.FOLLOW


def test_follow_probability_rolls_once_per_message_batch(monkeypatch):
	store = quiet_store(monkeypatch)
	config = make_config(enable_follow=True)
	store.set_follow("group-1", 10, 0.75, 100.0, config)
	session = store.session("group-1")
	
	# 摇不中：这一批消息只记录 不开窗 反复 tick 也不会重新摇
	monkeypatch.setattr(state, "roll_chance", lambda chance: False)
	for now in (101.0, 105.0, 120.0):
		assert store.decide("group-1", now, config) is None
	
	# 下一条消息换了批次 再摇一次 这次摇中
	session.last_message_at = 130.0
	monkeypatch.setattr(state, "roll_chance", lambda chance: True)
	assert store.decide("group-1", 131.0, config).reason is WakeReason.FOLLOW


def test_listen_command_opens_queries_and_closes(monkeypatch):
	store = quiet_store(monkeypatch)
	config = make_config(enable_follow=True)
	
	# 没在跟随时查询
	assert store.listen_command("group-1", None, None, False, 100.0, config) == {"ok": True, "listening": None}
	
	# 开窗：默认概率来自配置 时长换算成分钟
	opened = store.listen_command("group-1", 15, None, False, 100.0, config)
	assert opened["ok"] is True
	assert opened["listening"] == {"remaining_minutes": 15.0, "probability": 0.75}
	assert store.is_following("group-1", config, 100.0)
	
	# 再查询拿到当前状态
	status = store.listen_command("group-1", None, None, False, 700.0, config)
	assert status["listening"] == {"remaining_minutes": 5.0, "probability": 0.75}
	
	# 关窗
	assert store.listen_command("group-1", None, None, True, 800.0, config) == {"ok": True, "listening": None}
	assert not store.is_following("group-1", config, 800.0)


def test_listen_command_rejects_bad_arguments(monkeypatch):
	store = quiet_store(monkeypatch)
	disabled = make_config()
	
	# 跟随没启用时工具直接不可用
	assert store.listen_command("group-1", 15, None, False, 100.0, disabled) == {"ok": False, "reason": "follow-disabled"}
	
	config = make_config(enable_follow=True)
	assert store.listen_command("group-1", 0, None, False, 100.0, config) == {"ok": False, "reason": "invalid-minutes"}
	assert store.listen_command("group-1", 241, None, False, 100.0, config) == {"ok": False, "reason": "invalid-minutes"}
	assert store.listen_command("group-1", 15, 1.5, False, 100.0, config) == {"ok": False, "reason": "invalid-probability"}


def test_follow_window_survives_shorter_active_config(monkeypatch):
	store = quiet_store(monkeypatch)
	config = make_config(enable_follow=True)
	store.set_follow("group-1", 60, 1.0, 100.0, config)
	
	# 窗口 60 分钟 但配置里 duration_minutes 只有 10 分钟：提交一次不能把窗口掐成 10 分钟
	store.on_submit("group-1", 1100.0, state.WakeDecision(WakeReason.FOLLOW, 0, 1100.0), config)
	session = store.session("group-1")
	session.in_flight = False
	session.last_message_at = 1720.0
	
	store.expire("group-1", 1760.0, config)
	assert store.session("group-1").state is ChatState.ACTIVE
	assert store.is_following("group-1", config, 1760.0)
	
	# 窗口到期才回潜水
	session.last_message_at = 4600.0
	store.expire("group-1", 4640.0, config)
	assert store.session("group-1").state is ChatState.DIVING


def test_closing_follow_keeps_chat_state_until_expire(monkeypatch):
	store = quiet_store(monkeypatch)
	config = make_config(enable_follow=True)
	store.set_follow("group-1", 10, 0.75, 100.0, config)
	store.clear_follow("group-1")
	
	assert not store.is_following("group-1", config, 101.0)
	assert store.session("group-1").state is ChatState.ACTIVE
	
	store.expire("group-1", 100.0 + 10 * 60 + 1, config)
	assert store.session("group-1").state is ChatState.DIVING


def test_follow_uses_its_own_rate_limits(monkeypatch):
	store = quiet_store(monkeypatch)
	config = make_config(
		enable_follow=True,
		follow_min_interval_seconds=5.0,
		follow_max_submit_per_minute=2,
	)
	session = store.session("group-1")
	session.state = ChatState.ACTIVE
	session.follow_until = 200.0
	decision = state.WakeDecision(WakeReason.FOLLOW, 0, 100.0)
	
	store.on_submit("group-1", 100.0, decision, config)
	session.in_flight = False
	
	# 跟随最小间隔 5 秒
	assert not store.can_submit("group-1", 103.0, config)
	assert store.can_submit("group-1", 106.0, config)


def test_private_message_always_wakes_even_inside_follow_window(monkeypatch):
	store = quiet_store(monkeypatch)
	config = make_config(enable_follow=True)
	monkeypatch.setattr(state, "roll_chance", lambda chance: False)
	
	# 私聊被叫必然命中：哪怕窗口概率是 0 也不会被跟随概率吞掉
	store.set_follow("private-1", 30, 0.0, 100.0, config)
	reason = store.on_message("private-1", make_entry(FakeEvent(group=False, text="嗯"), addressed=True), config, now=101.0)
	assert reason is WakeReason.AT
	
	decision = store.decide("private-1", 102.0, config)
	assert decision is not None and decision.reason is WakeReason.AT
	assert store.can_submit("private-1", 102.0, config)


def test_submit_rate_limit_is_per_minute_and_private_is_exempt(monkeypatch):
	store = quiet_store(monkeypatch)
	config = make_config(max_submit_per_minute=1)
	decision = state.WakeDecision(WakeReason.AT, 100, 100.0)
	
	store.on_submit("group-1", 100.0, decision, config)
	store.session("group-1").in_flight = False
	assert not store.can_submit("group-1", 110.0, config)
	assert store.can_submit("group-1", 161.0, config)
	assert store.can_submit("private-1", 100.0, config)


def test_reply_finished_records_speech_and_resets_in_flight(monkeypatch):
	store = quiet_store(monkeypatch)
	config = make_config()
	decision = state.WakeDecision(WakeReason.AT, 100, 100.0)
	store.on_submit("group-1", 100.0, decision, config)
	
	store.on_reply_finished("group-1", True, 130.0, config)
	session = store.session("group-1")
	
	assert not session.in_flight
	assert session.last_reply_at == 130.0
	assert session.state is ChatState.ACTIVE
	
	other = store.session("group-2")
	other.in_flight = True
	
	store.on_reply_finished("group-2", False, 140.0, config)
	assert not store.session("group-2").in_flight
	assert store.session("group-2").last_reply_at == 0.0


def test_expire_clears_timeouts_and_returns_to_diving(monkeypatch):
	store = quiet_store(monkeypatch)
	config = make_config()
	session = store.session("group-1")
	session.in_flight = True
	session.in_flight_since = 100.0
	session.state = ChatState.ACTIVE
	session.active_until = 150.0
	session.last_message_at = 100.0
	
	store.expire("group-1", 400.0, config)
	
	assert not session.in_flight
	assert session.state is ChatState.DIVING


def test_idle_chat_state_returns_to_diving(monkeypatch):
	store = quiet_store(monkeypatch)
	config = make_config()
	session = store.session("group-1")
	session.state = ChatState.ACTIVE
	session.active_until = 10000.0
	session.last_message_at = 100.0
	session.state_since = 100.0
	
	store.expire("group-1", 100.0 + 6 * 60 + 1, config)
	
	assert session.state is ChatState.DIVING


def test_prune_drops_idle_sessions(monkeypatch):
	store = quiet_store(monkeypatch)
	session = store.session("group-1")
	session.last_message_at = 100.0
	session.state_since = 100.0
	
	store.prune(100.0 + 7200, idle_seconds=3600)
	
	assert "group-1" not in store.sessions
