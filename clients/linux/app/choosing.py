"""Which model works for the user, and with whose account: the part of the App
behind Settings, Models (app/Sources/ColleoApp: AppState+FirstModel,
ChatGPTPlanOption, AntigravityPlanOption, ToolSetupView, ChoreOrderView)."""

import time

import models
import plans

PLAN = {"codex": models.CHATGPT, "antigravity": models.AGY}
WATCH_S = 4  # how often to look whether a tool that is being set up is signed in
SET_UP_S = 15 * 60


class Choosing:
    def init_choosing(self):
        self.accounts = {}  # codex, claude, antigravity -> plans.FINDS; empty: never looked
        self.checking = False
        self.signing = {}  # cli -> {"page": url or None} or {"failed": why}
        self.logins = {}  # cli -> the running sign-in
        self.quota, self.quota_busy = None, False
        self.setting_up, self.setup_until, self.setup_problem = None, 0, ""
        self.setup_looks = 0  # how often to ask again after the terminal is through
        self.lists = {}  # provider -> its models
        if self.settings["provider"] == models.AGY:
            self.settings.set("model", models.named(self.settings["model"]))
        if not self.settings["provider"]:
            self.settings.set("pickedForMe", True)
            self.use(*models.first_working(self.saved_keys(), hosted=self.settings["colleoAI"]), quiet=True)
        elif self.settings["provider"] == models.AGY and not self.settings["agyAsMainModel"]:
            self.use(*models.first_working(self.saved_keys(), hosted=self.settings["colleoAI"]), quiet=True)

    def saved_keys(self):
        return self.port.keys() or ()

    def use(self, name, model, quiet=False):
        """Another provider with its model; what is running starts again with it."""
        s = self.settings
        changed = [s.set("provider", name), s.set("model", model)]
        if any(changed) and not quiet:
            self.brain_changed()
            self.send_settings()

    def brain_changed(self):
        self.port.stop_brain()
        self.reconnect()

    def chores(self):
        s = self.settings
        ready = [plans.BINARY[c] for c, state in self.accounts.items() if state == "signed-in"]
        return models.chores(s["choreOrder"], s["provider"], s["model"], self.saved_keys(), ready,
                             s["riskyConnections"], s["colleoAI"], s["agyAsMainModel"], s["choreModels"])  # fmt: skip

    # ---- the first model

    def pick_first_model(self, then):
        """Before the first connection: what is signed in here may beat the pick made from saved keys."""
        s = self.settings
        if not s["pickedForMe"] or not models.may_improve(s["provider"]):
            return then()

        def found(answer):
            self.accounts, pulled = answer or ({}, [])
            if s["pickedForMe"]:  # the user may have chosen meanwhile
                chatgpt = self.accounts.get("codex") == "signed-in"
                self.use(*models.first_working(self.saved_keys(), chatgpt, s["colleoAI"], pulled))
            then()
            self.port.changed()

        self.port.work(lambda: (plans.accounts(), plans.ollama()), found)
        return None

    @property
    def offer(self):
        chatgpt = self.accounts.get("codex") == "signed-in"
        return models.offer(
            self.settings["provider"], self.saved_keys(), chatgpt, self.settings["colleoAI"], self.words
        )

    def act_offer(self):
        """The one button that turns a model on that works."""
        name = (self.offer or {}).get("provider")
        if not name:
            return
        if name == models.CHATGPT:
            self.act_plan_use("codex", True)
        else:
            self.act_provider(name)
        if self.status == "off":
            self.connect()

    def act_provider(self, name):
        self.settings.set("pickedForMe", False)
        if name == models.CHATGPT:
            self.settings.set("before", [self.settings["provider"], self.settings["model"]])
        self.use(name, models.preselected(name))
        self.act_models()

    def key_changed(self, key="", saved=True):
        """A key was saved or replaced: the brain gets its keys when it starts."""
        self.lists = {}
        turn_on = models.after_key(self.settings["provider"], key) if saved else None
        if turn_on:
            self.settings.set("pickedForMe", False)
            self.use(turn_on, models.preselected(turn_on), quiet=True)
        self.act_models()
        self.brain_changed()

    def act_main_model(self, source, model):
        """The user's own choice in Settings, Models: where it comes from and which one."""
        self.settings.set("pickedForMe", False)
        self.use(source, model)

    def act_models(self, name=None):
        """The service's own list, for the places where a model is chosen."""
        name = name or self.settings["provider"]
        _, vendor, key, _, _ = models.provider(name)
        if name in self.lists or (key and key not in self.saved_keys()) or (not key and vendor != "ollama"):
            return

        def found(answer):
            got = models.model_list(answer) if answer is not None else []
            if not got:
                return
            self.lists[name] = got
            self.port.changed()

        if vendor == "ollama":
            return self.port.work(lambda: [{"id": m} for m in plans.ollama()], found)
        self.port.work(lambda: plans.models_of(vendor, self.port.key(key)), found)

    # ---- plans

    def act_accounts(self, quota=False, then=None):
        if self.checking:
            return
        self.checking = True

        def found(answer):
            self.checking = False
            self.accounts = answer or dict.fromkeys(plans.TOOLS, "unknown")
            if self.accounts.get("antigravity") != "signed-in":
                self.quota = None
            elif quota:
                self.act_quota()
            if then:
                then()
            self.port.changed()

        self.port.work(plans.accounts, found)

    def act_quota(self):
        if self.quota_busy:
            return
        self.quota_busy = True

        def found(left):
            self.quota_busy = False
            self.quota = left or self.quota
            self.port.changed()

        self.port.work(plans.quota, found)

    def act_plan_use(self, cli, on):
        """The user's own plan as the main model, and back to what was there before."""
        s, name = self.settings, PLAN[cli]
        if on == (s["provider"] == name) or (on and cli == "antigravity" and not s["agyAsMainModel"]):
            return
        s.set("pickedForMe", False)
        if on:
            if s["provider"] not in PLAN.values():
                s.set("before", [s["provider"], s["model"]])
            known = [m["id"] for m in self.engine_models("agy")]  # none until AGY has answered
            fits = cli == "antigravity" and (not known or s["model"] in known)
            self.use(name, models.named(s["model"]) if fits else models.provider(name)[3])
            if cli == "antigravity":
                self.act_quota()
        else:
            provider, model = s["before"] or (None, "")
            back = models.after_plan(provider)
            self.use(back, model if back == provider and model else models.preselected(back))

    def act_agy_main(self, on):
        """The switch marked SUPER RISKY."""
        if not on:
            self.act_plan_use("antigravity", False)
        if self.settings.set("agyAsMainModel", on):
            self.brain_changed()
        if on:
            self.act_plan_use("antigravity", True)
            self.act_accounts(quota=True)

    def engine_models(self, engine):
        """The models a coding tool offers, as the brain reports them."""
        return ((self.team or {}).get("models") or {}).get(engine) or []

    def sources(self):
        """Everything that can be Colleo's main model (ModelPicker.swift)."""
        s, keys, out = self.settings, self.saved_keys(), []
        for name, vendor, key, *_ in models.offered(s["agyAsMainModel"], s["colleoAI"]):
            plan = {models.AGY: "agy", models.CHATGPT: "codex"}.get(name)
            signed = self.accounts.get({"agy": "antigravity"}.get(plan, plan)) == "signed-in"
            out.append({
                "id": name, "title": f"{name} (SUPER RISKY)" if plan == "agy" else name, "engine": plan,
                "note": "Only shows how it works" if vendor == "fake" else "API key, costs money" if key else
                        "On this Mac" if vendor == "ollama" else "Included in your plan",
                "own": plan == "codex", "typed": vendor != "fake" and not plan,
                "ready": name == s["provider"] or (key in keys if key else signed if plan else True),
            })  # fmt: skip
        return out

    def act_risky(self, id, on):  # noqa: A002 - the page's own name
        s = self.settings
        rest = [x for x in s["riskyConnections"] if x != id]
        s.set("riskyConnections", [*rest, id] if on else rest)
        ids = [e["id"] for e in self.chores()[0]]
        s.set("choreOrder", [*ids, id] if on and id not in ids else ids)
        self.brain_changed()

    def act_chores(self, ids):
        s = self.settings
        s.set("riskyConnections", [x for x in s["riskyConnections"] if x in ids])
        if s.set("choreOrder", ids):
            self.brain_changed()

    def act_chore_model(self, id, model):  # noqa: A002 - the page's own name
        s = self.settings
        if s.set("choreModels", {**s["choreModels"], id: model}):
            self.brain_changed()

    # ---- signing in

    def act_sign_in(self, cli):
        if "page" in self.signing.get(cli, ()):
            return
        self.signing[cli] = {"page": None}
        state = {"cancelled": False, "ended": False}

        def page(url):
            if "page" in self.signing.get(cli, ()):
                self.signing[cli] = {"page": url}
                self.port.changed()

        def done(code, late):
            state["ended"] = True

            def checked(after):
                if self.logins.get(cli) is not entry:
                    return  # cancelled while only the last check ran
                del self.logins[cli]
                self.accounts = after = after or {}
                why = plans.failure(cli, code, late, state["cancelled"], after.get(cli))
                if why:
                    self.signing[cli] = {"failed": self.words(*why)}
                else:
                    self.signing.pop(cli, None)
                    self.new_sign_in(cli)
                self.port.changed()

            self.port.work(plans.accounts, checked)

        entry = {"state": state, "run": None}
        self.logins[cli] = entry

        def started(run):
            entry["run"] = run
            if run is None:
                self.logins.pop(cli, None)
                self.accounts = {**self.accounts, cli: "missing"}
                self.signing[cli] = {"failed": self.words(
                    "The Codex CLI is not installed. Install it (github.com/openai/codex), then sign in here." if cli == "codex" else
                    "The Antigravity CLI (agy) is not installed. Install it from antigravity.google/docs/install, then sign in here.")}  # fmt: skip
            elif state["cancelled"]:
                run.cancel()
            self.port.changed()

        self.port.sign_in(cli, started, page, done)

    def act_sign_in_cancel(self, cli):
        entry = self.logins.get(cli)
        if not entry:
            return
        entry["state"]["cancelled"] = True
        if not entry["state"]["ended"]:
            if entry["run"]:
                self.port.work(entry["run"].cancel, lambda _: None)
            return
        del self.logins[cli]  # only the last check runs, which may hang: its answer no longer counts
        self.signing[cli] = {"failed": self.words("Sign-in cancelled.")}

    def new_sign_in(self, cli):
        if self.settings["provider"] != PLAN[cli]:
            self.act_plan_use(cli, True)
        else:
            if cli == "antigravity":
                self.act_quota()
            self.brain_changed()

    # ---- setting a tool up in a terminal

    def act_tool(self, cli):
        if self.setting_up:
            return

        def opened(why):
            self.setup_problem = self.words(why) if why else ""
            if why:
                self.setting_up = None
            else:
                self.port.later(WATCH_S, self.watch_tool)
            self.port.changed()

        self.setting_up, self.setup_until, self.setup_looks = cli, time.monotonic() + SET_UP_S, 2
        self.port.work(lambda: plans.set_up(cli, self.port.folder()), opened)

    def act_tool_cancel(self):
        self.setting_up = None

    def watch_tool(self):
        cli = self.setting_up
        if not cli:
            return
        if time.monotonic() > self.setup_until:
            self.setting_up = None
            return self.port.changed()
        ended = plans.set_up_ended(cli, self.port.folder())  # asked before the tool is: it may end meanwhile

        def looked():
            if self.setting_up != cli:
                return
            if self.accounts.get(cli) == "signed-in":
                self.setting_up = None
                self.port.come_forward()
            elif ended and self.setup_looks:  # the tool asks its maker, which can take longer than Colleo waits
                self.setup_looks -= 1
                self.port.later(WATCH_S, self.watch_tool)
            elif ended:  # nothing more will come, so no wheel turns for a quarter of an hour
                self.setting_up = None
                self.setup_problem = self.words("{0} does not say that it is signed in. Try again.", plans.TOOLS[cli])
                self.port.come_forward()
            else:
                self.port.later(WATCH_S, self.watch_tool)

        return self.act_accounts(then=looked) if not self.checking else self.port.later(1, self.watch_tool) and None

    # ---- what Settings shows

    def included_ai(self):
        """Colleo's own AI, from what the team's server says (ColleoAI.swift)."""
        phone = self.phone or {}
        ai = phone.get("ai")
        # Without a connection nothing is known about the account: keep what was.
        if ai or phone.get("state") != "on" or not phone.get("hosted"):
            self.settings.set("colleoAI", bool(ai))
        before, now = self.ai_left, ai and ai["left"]
        self.ai_left = now
        if before is not None and now is not None and ((before > 20 >= now) or before > 0 >= now):
            text = self.ai_words(ai)
            if now <= 0:
                text += " " + self.words("Until then, choose your ChatGPT plan or your own key in Settings.")
            self.port.notify(self.words("Included AI"), text)

    ai_left = None

    def ai_words(self, ai):
        w = self.words
        more = w("More comes on {0}.", w.day(ai["next"])) if ai.get("next") else w("More comes with your next payment.")
        if ai["left"] <= 0:
            return w("This week's AI is used up. {0}", more)
        return w("{0}% of this week's AI is left. {1}", ai["left"], more)

    def choosing_view(self):
        s, w = self.settings, self.words
        chosen, others = self.chores()
        ai = (self.phone or {}).get("ai")
        return {
            "accounts": self.accounts, "signing": self.signing, "quota": self.quota, "quotaBusy": self.quota_busy,
            "signText": {c: w(plans.summary(c, self.accounts.get(c))) for c in PLAN},
            "settingUp": self.setting_up, "setupProblem": self.setup_problem,
            "chores": chosen, "moreChores": others, "risky": s["riskyConnections"],
            "providers": [dict(zip(("name", "vendor", "key", "model", "where"), p))
                          for p in models.offered(s["agyAsMainModel"], s["colleoAI"])],
            "keyNames": models.KEYS, "lists": self.lists, "offer": self.offer, "sources": self.sources(),
            "included": self.ai_words(ai) if ai else "", "picks": models.picks_note(s["provider"], s["model"], w),
        }  # fmt: skip
