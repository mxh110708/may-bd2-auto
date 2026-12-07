using System.Text.Json.Nodes;
using static Dustweave.DailyData;
namespace Dustweave;

public static class DailyVoting
{
    public const string Stage = "voting";
    public const string SaveRole = "voting.save";
    public const string MissionsRole = "voting.missions_claim";
    public static readonly string[] Prefixes = ["voting"];

    private static readonly string[] VotingSurfaces =
    [
        "CharacterVotingPopupUI",
        "CharacterVotingMissionPopupUI",
        "CharacterVotingRewardPopupUI",
        "CharacterVotingRankingUI",
        "CharacterVotingUI",
        "CharacterVotingMainUI"
    ];

    public static JsonObject State(JsonObject evidence) => DailyData.State(evidence, "voting.native", "$self");

    public static bool CanResume(DailyStageFrame frame) =>
        DailyNavigationDecision.Types(frame.Frame).Overlaps(VotingSurfaces);

    public static bool RefreshReady(JsonObject state)
    {
        if (B(state["Ended"]) || B(state["InResultPeriod"]) || B(state["InAggregation"])
            || !B(state["Active"]) || !B(state["Unlocked"]))
            return true;
        return B(state["InfoLoaded"]) && B(state["MenuButtonVisible"]);
    }

    public static IEnumerable<DailyBusinessProof> Proofs()
    {
        yield return new(MissionsRole, Stage, Prefixes, VerifyMissions, ["missions.clear"], [Stage]);
        yield return new(SaveRole, Stage, Prefixes, VerifyVote, [SaveRole], [Stage]);
    }

    public static JsonObject VerifyMissions(JsonObject op, JsonArray events, JsonObject after)
    {
        var before = op["before"]!.AsObject();
        Identity(before, after);
        var b = State(before);
        var a = State(after);
        var responses = Responses("missions.clear", events, before, after, 1, 20);
        var readyIds = Rows(b["Missions"]).Where(m => B(m["Claimable"])).Select(m => N(m["Id"])).ToArray();
        Require(readyIds.Length > 0 || B(b["MissionAllClaimable"]), "No claimable voting missions before claim");
        var afterById = Rows(a["Missions"]).ToDictionary(m => N(m["Id"]));
        Require(readyIds.All(id => afterById.TryGetValue(id, out var row) && B(row["Complete"])), "Claimed voting mission cache did not advance");
        Require(!B(a["MissionAllClaimable"]), "Voting mission claim-all remains active");
        long normalDelta = N(a["NormalTicketBalance"]) - N(b["NormalTicketBalance"]);
        long additionalDelta = N(a["AdditionalTicketBalance"]) - N(b["AdditionalTicketBalance"]);
        return O(
            ("claimed", Array(readyIds.Select(id => (JsonNode?)JsonValue.Create(id)))),
            ("responses", responses.Length),
            ("normal_delta", normalDelta),
            ("additional_delta", additionalDelta));
    }

    public static JsonObject VerifyVote(JsonObject op, JsonArray events, JsonObject after)
    {
        var before = op["before"]!.AsObject();
        var scope = op["scope"]!.AsObject();
        Identity(before, after);
        var b = State(before);
        var a = State(after);
        var reply = Response(SaveRole, events, before, after);
        long candidateId = N(scope["candidate_id"]);
        long uniqueCharId = N(scope["unique_char_id"]);
        long voteCount = N(scope["vote_count"]);
        long voteType = N(scope["vote_type"]);
        bool usesNormal = B(scope["uses_normal_ticket"]);
        long ticketCost = Math.Max(1, N(scope["ticket_cost"]));
        long expectedSpent = checked(voteCount * ticketCost);
        Require(candidateId > 0 && uniqueCharId > 0 && voteCount > 0, "Invalid voting proof scope");
        var voteInfo = reply!["VoteInfo"] as JsonObject;
        long confirmedCandidate = voteInfo == null ? 0 : N(voteInfo["candidateId"] ?? voteInfo["CandidateId"]);
        Require(voteInfo != null && confirmedCandidate == candidateId, "CharVoteSaveResponse candidate differs");
        long actualSpent = usesNormal
            ? N(b["NormalTicketBalance"]) - N(a["NormalTicketBalance"])
            : N(b["AdditionalTicketBalance"]) - N(a["AdditionalTicketBalance"]);
        Require(actualSpent == expectedSpent, "Vote ticket debit differs from confirmed vote count");
        var newRewards = reply["NewRewardInfo"] as JsonArray ?? new JsonArray();
        bool hasBundle = reply["RewardInfoBundle"] is JsonObject;
        return O(
            ("candidate_id", candidateId),
            ("unique_char_id", uniqueCharId),
            ("vote_count", voteCount),
            ("vote_type", voteType),
            ("uses_normal_ticket", usesNormal),
            ("spent", actualSpent),
            ("new_rewards", newRewards.Count),
            ("has_reward_bundle", hasBundle),
            ("mode", Copy(scope["mode"])));
    }

    public static JsonObject PlanVote(JsonObject state, VotingPreferences prefs, Func<int, int>? randomIndex = null)
    {
        if (!prefs.Enabled)
            return O(("state", "skip"), ("reason", "disabled"));
        if (!B(state["Active"]))
            return O(("state", "skip"), ("reason", "voting_inactive"));
        if (!B(state["Unlocked"]))
            return O(("state", "skip"), ("reason", "voting_locked"));
        if (B(state["Ended"]) || B(state["InResultPeriod"]))
            return O(("state", "skip"), ("reason", "voting_ended"));
        if (B(state["InAggregation"]))
            return O(("state", "skip"), ("reason", "voting_aggregating"));
        if (!B(state["InVotingWindow"]))
            return O(("state", "skip"), ("reason", "voting_not_open"));

        var candidates = Rows(state["Candidates"]);
        if (candidates.Length == 0)
            return O(("state", "skip"), ("reason", "voting_no_candidates"));

        long normalCost = Math.Max(1, N(state["NormalTicketCost"]));
        long addCost = Math.Max(1, N(state["AdditionalTicketCost"]));
        long normalAvail = N(state["NormalTicketBalance"]) / normalCost;
        long addAvail = N(state["AdditionalTicketBalance"]) / addCost;
        if (normalAvail <= 0 && addAvail <= 0)
            return O(("state", "done"), ("reason", "voting_no_tickets"));

        Func<int, int> pick = randomIndex ?? (count => Random.Shared.Next(count));
        bool fallbackToRandom = false;

        if (prefs.TargetUniqueCharId > 0)
        {
            var target = candidates.FirstOrDefault(c => N(c["UniqueCharId"]) == prefs.TargetUniqueCharId);
            if (target != null)
            {
                bool votedNormal = B(target["VotedNormalToday"]);
                if (!votedNormal)
                {
                    if (normalAvail > 0)
                        return Ready(target, voteType: 0, voteCount: 1, usesNormal: true, ticketCost: normalCost, mode: "target", fallback: false);
                    return Ready(target, voteType: 0, voteCount: 1, usesNormal: false, ticketCost: addCost, mode: "target", fallback: false);
                }
                if (addAvail > 0)
                    return Ready(target, voteType: 1, voteCount: checked((int)Math.Min(addAvail, 100000)), usesNormal: false, ticketCost: addCost, mode: "target", fallback: false);
                // Chosen character already received today's normal vote and no additional tickets remain.
                // Never spend leftover daily normal tickets on other candidates (their competitors).
                return O(("state", "done"), ("reason", "voting_target_complete"));
            }
            // Chosen character is not in the current round's advancing candidates -> true random fallback.
            fallbackToRandom = true;
        }

        string mode = fallbackToRandom ? "fallback_random" : "random";
        if (normalAvail > 0)
        {
            var unvoted = candidates.Where(c => !B(c["VotedNormalToday"])).ToArray();
            if (unvoted.Length > 0)
            {
                var chosen = unvoted[pick(unvoted.Length)];
                return Ready(chosen, voteType: 0, voteCount: 1, usesNormal: true, ticketCost: normalCost, mode: mode, fallback: fallbackToRandom);
            }
        }
        if (addAvail > 0)
        {
            var chosen = candidates[pick(candidates.Length)];
            if (!B(chosen["VotedNormalToday"]))
                return Ready(chosen, voteType: 0, voteCount: 1, usesNormal: false, ticketCost: addCost, mode: mode, fallback: fallbackToRandom);
            return Ready(chosen, voteType: 1, voteCount: checked((int)Math.Min(addAvail, 100000)), usesNormal: false, ticketCost: addCost, mode: mode, fallback: fallbackToRandom);
        }
        return O(("state", "done"), ("reason", "voting_no_tickets"));
    }

    private static JsonObject Ready(JsonObject candidate, int voteType, int voteCount, bool usesNormal, long ticketCost, string mode, bool fallback) => O(
        ("state", "ready"),
        ("candidate_id", N(candidate["CandidateId"])),
        ("unique_char_id", N(candidate["UniqueCharId"])),
        ("vote_type", voteType),
        ("vote_count", voteCount),
        ("uses_normal_ticket", usesNormal),
        ("ticket_cost", ticketCost),
        ("mode", mode),
        ("fallback_to_random", fallback));

    private static bool HasClaimableMissions(JsonObject state) =>
        B(state["MainMissionRedDot"]) || B(state["MissionAllClaimable"]) || Rows(state["Missions"]).Any(m => B(m["Claimable"]));

    private static JsonArray PendingMissionTasks(JsonObject state)
    {
        var pending = new JsonArray();
        foreach (var m in Rows(state["Missions"]))
        {
            if (B(m["Complete"])) continue;
            long id = N(m["Id"]), val = N(m["Value"]), req = N(m["Required"]);
            long condType = N(m["ConditionType"]), condSub = N(m["ConditionSubType"]);
            string title = (condType, condSub) switch
            {
                (31, 1) => $"投票券任务：每日任务完成数（{req}）",
                (10, 3001) => "投票券任务：在镜中之战战斗",
                (6, 7) => "投票券任务：开始烹饪",
                _ => $"投票券任务 #{id}"
            };
            pending.Add(O(
                ("key", $"voting:{N(state["EventId"])}:{id}"),
                ("group", "event"),
                ("id", id),
                ("title", title),
                ("progress", val),
                ("required", req),
                ("status", B(m["Claimable"]) ? "claimable" : "pending")));
        }
        return pending;
    }

    private static async Task<JsonObject?> ClaimMissionsAsync(DailyWorkflow w)
    {
        var state = State(await w.Evidence(Prefixes));
        if (!HasClaimableMissions(state)) return null;
        if (!await w.Has("CharacterVotingMissionPopupUI"))
        {
            string host = await w.Has("CharacterVotingUI") ? "CharacterVotingUI" : "CharacterVotingMainUI";
            await w.Step(host, operation: "voting_open_missions", expect: "CharacterVotingMissionPopupUI", reason: "检查并领取角色人气投票券任务奖励");
        }
        var e = await w.WaitEvidence(Prefixes, x => B(State(x)["MissionOpen"]), 15, "投票券任务弹窗未就绪");
        state = State(e);
        JsonObject? claimResult = null;
        if (B(state["MissionAllClaimable"]))
        {
            var scope = O(("event_id", N(state["EventId"])), ("mission_group_id", N(state["MissionGroupId"])));
            var op = await w.TransactObserved(MissionsRole, scope,
                O(("ui", "CharacterVotingMissionPopupUI"), ("operation", "voting_claim_missions"), ("reason", "一键领取角色人气投票券任务奖励")), e, 40);
            claimResult = op["result"]!.DeepClone().AsObject();
            claimResult["id"] = Copy(op["id"]);
            await w.Driver.DismissRewardAsync(["CharacterVotingMissionPopupUI", "CharacterVotingUI", "CharacterVotingMainUI"], true);
            await w.WaitEvidence(Prefixes, x => !B(State(x)["MissionAllClaimable"]), 15, "等待投票券任务状态刷新");
        }
        if (await w.Has("CharacterVotingMissionPopupUI"))
            await w.Step("CharacterVotingMissionPopupUI", back: true, absent: "CharacterVotingMissionPopupUI", reason: "关闭投票券任务弹窗");
        return claimResult;
    }

    private static async Task LeaveAsync(DailyWorkflow w)
    {
        if (await w.Has("RewardReceivePopupUI"))
            await w.Driver.DismissRewardAsync(["CharacterVotingUI", "CharacterVotingMainUI", "MenuUI"], true);
        foreach (string ui in VotingSurfaces)
        {
            if (await w.Has(ui))
                await w.Step(ui, back: true, absent: ui, reason: "关闭角色人气投票界面返回主菜单");
        }
        if (!await w.Has("MenuUI"))
            await w.Home(Stage);
    }

    public static async Task<JsonObject> Run(DailyWorkflow w)
    {
        var prefs = w.Settings.Voting;
        if (!prefs.Enabled)
            return DailyWorkflow.Skipped("disabled");

        if (!CanResume(await w.Observe()))
            await w.Home(Stage);
        else if (await w.Has("RewardReceivePopupUI"))
            await w.Driver.DismissRewardAsync(["CharacterVotingUI", "CharacterVotingMainUI", "MenuUI"], true);

        var initial = State(await w.Evidence(Prefixes));
        if (!B(initial["Active"]))
        {
            await LeaveAsync(w);
            return DailyWorkflow.Skipped("voting_inactive");
        }
        if (!B(initial["Unlocked"]))
        {
            await LeaveAsync(w);
            return DailyWorkflow.Skipped("voting_locked");
        }

        if (await w.Has("MenuUI") && !CanResume(await w.Observe()))
        {
            await w.Step("MenuUI", operation: "voting_refresh", reason: "刷新角色人气投票期数与投票券任务进度");
            await w.WaitEvidence(Prefixes, x => RefreshReady(State(x)), 20, "等待角色人气投票信息同步");
        }

        var current = State(await w.Evidence(Prefixes));
        var preCheck = PlanVote(current, prefs);
        if (S(preCheck["state"]) == "skip")
        {
            await LeaveAsync(w);
            return DailyWorkflow.Skipped(S(preCheck["reason"]));
        }

        // Enter CharacterVotingMainUI if we are still on MenuUI.
        if (!CanResume(await w.Observe()))
        {
            if (!B(current["MenuButtonVisible"]))
            {
                var readyEvidence = await w.WaitEvidence(Prefixes, x => RefreshReady(State(x)), 15, "等待主菜单人气投票入口就绪");
                current = State(readyEvidence);
                preCheck = PlanVote(current, prefs);
                if (S(preCheck["state"]) == "skip")
                {
                    await LeaveAsync(w);
                    return DailyWorkflow.Skipped(S(preCheck["reason"]));
                }
            }
            if (!CanResume(await w.Observe()))
            {
                await w.Step("MenuUI", operation: "voting_open", expect: "CharacterVotingMainUI", reason: "进入角色人气投票界面");
                await w.WaitEvidence(Prefixes, x => B(State(x)["MainOpen"]), 20, "等待角色人气投票大厅加载");
            }
        }

        var missionClaims = new JsonArray();
        var voteOps = new JsonArray();
        int totalVotesCast = 0;
        bool usedFallbackRandom = false;

        // Pass 0: claim any ready voting missions BEFORE voting so we spend all today's tickets.
        var preClaim = await ClaimMissionsAsync(w);
        if (preClaim != null) missionClaims.Add(preClaim);

        // Execute voting & post-vote mission/reward check (bounded: at most 2 passes, 20 total votes).
        string finalReason = "";
        for (int pass = 0; pass < 2; pass++)
        {
            for (int step = 0; step < 20; step++)
            {
                current = State(await w.Evidence(Prefixes));
                var plan = PlanVote(current, prefs);
                string planState = S(plan["state"]);
                if (planState == "skip")
                {
                    finalReason = S(plan["reason"]);
                    break;
                }
                if (planState == "done")
                {
                    finalReason = S(plan["reason"]);
                    break;
                }

                long candidateId = N(plan["candidate_id"]);
                int uniqueCharId = checked((int)N(plan["unique_char_id"]));
                int voteType = checked((int)N(plan["vote_type"]));
                int voteCount = checked((int)N(plan["vote_count"]));
                bool usesNormal = B(plan["uses_normal_ticket"]);
                long ticketCost = N(plan["ticket_cost"]);
                if (B(plan["fallback_to_random"])) usedFallbackRandom = true;

                if (await w.Has("CharacterVotingPopupUI"))
                    await w.Step("CharacterVotingPopupUI", back: true, absent: "CharacterVotingPopupUI", reason: "关闭旧的投票确认弹窗");
                if (!await w.Has("CharacterVotingUI"))
                {
                    await w.Step("CharacterVotingMainUI", operation: "voting_open_board", expect: "CharacterVotingUI", reason: "进入当前回合角色投票列表");
                    await w.WaitEvidence(Prefixes, x => B(State(x)["VotingOpen"]), 20, "等待当前回合候选列表加载");
                }

                await w.Step("CharacterVotingUI", operation: "voting_open_candidate", value: uniqueCharId, expect: "CharacterVotingPopupUI", reason: "打开指定候选角色投票确认弹窗");
                var popupEv = await w.WaitEvidence(Prefixes, x =>
                {
                    var p = State(x)["Popup"] as JsonObject;
                    return p != null && B(p["Open"]) && N(p["CandidateId"]) == candidateId && N(p["UniqueCharId"]) == uniqueCharId;
                }, 15, "等待投票确认弹窗加载");

                if (voteType == 1 && voteCount > 1)
                {
                    await w.Step("CharacterVotingPopupUI", operation: "voting_set_count", value: voteCount, reason: "设置额外投票数量");
                    popupEv = await w.WaitEvidence(Prefixes, x =>
                    {
                        var p = State(x)["Popup"] as JsonObject;
                        return p != null && B(p["Open"]) && N(p["SliderCount"]) == voteCount;
                    }, 15, "等待额外投票数量生效");
                }

                var popupState = State(popupEv)["Popup"]!.AsObject();
                Require(B(popupState["CanAfford"]), "投票券余额不足，未提交投票");
                Require(B(popupState["IsNormalMode"]) == (voteType == 0), "投票模式与计划不一致，未提交投票");

                var scope = O(
                    ("event_id", N(current["EventId"])),
                    ("round", N(current["CurrentRound"])),
                    ("candidate_id", candidateId),
                    ("unique_char_id", uniqueCharId),
                    ("vote_count", voteCount),
                    ("vote_type", voteType),
                    ("uses_normal_ticket", usesNormal),
                    ("ticket_cost", ticketCost),
                    ("mode", Copy(plan["mode"])));
                var confirmCmd = O(
                    ("ui", "CharacterVotingPopupUI"),
                    ("operation", "voting_confirm"),
                    ("items", new JsonArray(candidateId, uniqueCharId, voteCount, voteType)),
                    ("reason", voteType == 0 ? "投出今日普通投票" : "投出额外投票券"));

                var op = await w.TransactObserved(SaveRole, scope, confirmCmd, popupEv, 40);
                var opResult = op["result"]!.DeepClone().AsObject();
                opResult["id"] = Copy(op["id"]);
                voteOps.Add(opResult);
                totalVotesCast += voteCount;

                // Dismiss auto-granted vote-count RewardReceivePopupUI and wait for RefreshAfterVote to settle.
                await w.Driver.DismissRewardAsync(["CharacterVotingUI", "CharacterVotingMainUI"], true, async () =>
                {
                    var e = await w.Evidence(Prefixes);
                    var st = State(e);
                    var p = st["Popup"] as JsonObject;
                    return (p == null || !B(p["Open"])) && !DailyNavigationDecision.Types(e["Frame"]!.AsObject()).Contains("RewardReceivePopupUI");
                });
            }

            // Post-vote mission & reward check: claim any newly unlocked voting missions; if more tickets arrive, vote again.
            if (await w.Has("RewardReceivePopupUI"))
                await w.Driver.DismissRewardAsync(["CharacterVotingUI", "CharacterVotingMainUI"], true);
            var postClaim = await ClaimMissionsAsync(w);
            if (postClaim == null) break;
            missionClaims.Add(postClaim);
            if (N(postClaim["normal_delta"]) <= 0 && N(postClaim["additional_delta"]) <= 0) break;
        }

        // Final check of cumulative vote-count rewards and remaining pending voting missions.
        var finalState = State(await w.Evidence(Prefixes));
        var countRewards = Rows(finalState["CountRewards"]);
        int claimedCountRewards = countRewards.Count(r => B(r["Claimed"]));
        var pendingTasks = PendingMissionTasks(finalState);

        await LeaveAsync(w);

        bool didWork = totalVotesCast > 0 || missionClaims.Count > 0;
        string stateOut = didWork ? "completed" : "skipped";
        string reasonOut = didWork
            ? (usedFallbackRandom ? "voting_completed_fallback_random" : prefs.TargetUniqueCharId > 0 ? "voting_completed_target" : "voting_completed_random")
            : (finalReason.Length > 0 ? finalReason : "voting_no_tickets");

        return O(
            ("state", stateOut),
            ("reason", reasonOut),
            ("event_id", N(finalState["EventId"])),
            ("round", N(finalState["CurrentRound"])),
            ("target_unique_char_id", prefs.TargetUniqueCharId),
            ("fallback_to_random", usedFallbackRandom),
            ("votes_cast", totalVotesCast),
            ("mission_claims", missionClaims),
            ("operations", voteOps),
            ("count_rewards_claimed", claimedCountRewards),
            ("count_rewards_total", countRewards.Length),
            ("pending_tasks", pendingTasks),
            ("engine", "dotnet-voting-v1"));
    }
}
