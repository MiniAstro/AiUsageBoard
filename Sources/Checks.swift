import Foundation
@main enum Checks {
    static func main() throws {
        if CommandLine.arguments.count == 3 {
            let root = URL(fileURLWithPath: CommandLine.arguments[2])
            if CommandLine.arguments[1] == "save" {
                let rate = Rate(day: "2026-01-01", won: 1350)
                try JSONEncoder().encode(rate).write(to: root.appendingPathComponent("ecb.json"))
                try Currency.toggle(root)
                var settings = Names()
                settings.setAlias("Custom", for: "gen1")
                try settings.save(root)
            } else {
                let restored = Names.read(root)
                precondition(restored.custom?["gen1"] == "Custom")
                precondition(Currency.read(root).amount(2) == "₩2,700")
            }
            return
        }
        let directory = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
        try FileManager.default.createDirectory(at: directory, withIntermediateDirectories: true)
        defer { try? FileManager.default.removeItem(at: directory) }
        let registry = directory.appendingPathComponent("display-codes.json")
        precondition(Names.reserved("ABC123", registry: registry))
        try Data(#"{"offline":{"code":"ABC123"}}"#.utf8).write(to: registry)
        precondition(Names.reserved("ABC123", registry: registry))
        precondition(!Names.reserved("DEF456", registry: registry))
        try Data(#"{"claude:salted":{"code":"ABC123","generation":"11111111111111111111111111111111","saltVersion":1}}"#.utf8).write(to: registry)
        precondition(Names.reserved("ABC123", registry: registry))
        precondition(!Names.reserved("DEF456", registry: registry))
        var names = Names.read(directory)
        precondition(names.labels.allSatisfy { $0.isEmpty })
        precondition(!Names.valid("a@b") && !Names.valid("123456789"))
        var legacy = Names()
        legacy.labels = ["", "", "직접설정"]
        legacy.bindings = nil
        legacy.version = nil
        try legacy.save(directory)
        let migrated = Names.read(directory)
        precondition(migrated.version == 3 && migrated.labels == ["", "", "직접설정"] && migrated.bindings == ["", "", ""])
        // Existing v3 saved aliases with positional labels and custom map remain readable without data loss.
        let savedV3 = #"{"version":3,"labels":["","업무용","","","",""],"bindings":["","gen-slot","","","",""],"custom":{"gen-custom":"보조"}}"#
        try Data(savedV3.utf8).write(to: directory.appendingPathComponent("names.json"))
        let restoredV3 = Names.read(directory)
        precondition(restoredV3.labels.count == 6 && restoredV3.labels[1] == "업무용" && restoredV3.custom?["gen-custom"] == "보조")
        var edit = AccountEdit(generation: "a", alias: "draft")
        precondition(!edit.matches("b") && !edit.matches(nil))
        edit.reset("b", label: "B1A2C3")
        precondition(edit.alias == "B1A2C3" && edit.matches("b"))
        precondition(refreshMessage(success: true, saved: false) == "별칭 저장 실패")
        var gate = DisplayGate()
        precondition(!gate.ready)
        gate.finish(success: true)
        precondition(gate.ready)
        gate.refresh()
        precondition(!gate.ready)
        gate.finish(success: false)
        precondition(!gate.ready)
        gate.finish(success: true)
        precondition(gate.ready)

        let row = Row(at: 123, short: nil, week: nil, service: "Codex", slot: 0, generation: "first", code: "ABC123")
        var gemRow = Row(at: 123, short: Limit(left: 60, reset: 500), week: Limit(left: 40, reset: 10_000),
                         geminiPlan: "AI Pro", service: "Gemini", sourceLabel: "Gemini CLI", generation: "second", code: "XYZ987")
        names.setAlias("내코덱스", for: "first")
        precondition(names.title(0, row: row) == "내코덱스" && names.title(1, row: gemRow) == "XYZ987")
        names.setAlias(nil, for: "first")
        precondition(names.title(0, row: row) == "ABC123")
        names.setAlias("업무", for: "first")
        try names.save(directory)
        let namesMode = (try FileManager.default.attributesOfItem(
            atPath: directory.appendingPathComponent("names.json").path
        )[.posixPermissions] as? NSNumber)?.intValue
        precondition(namesMode == 0o600)
        let loaded = Names.read(directory)
        precondition(loaded.title(0, row: row) == "업무" && loaded.title(1, row: gemRow) == "XYZ987")

        let summary = Snapshot(local: Money(at: 123, day: nil, month: nil), codex: [row], rows: [])
        var plans = PlanSettings()
        let mixed = Snapshot(local: summary.local, codex: [row], rows: [gemRow])
        var cliRow = row
        cliRow.cliSnapshot = true
        cliRow.codexPlan = "Pro"
        func cliTitle(_ source: Row, at time: Double) -> String {
            let data = Snapshot(local: summary.local, codex: [source], rows: [])
            precondition(data.withoutCLI().codex.isEmpty)
            return Board(snapshot: data, now: time, currency: Currency(rate: nil, requested: false),
                         names: names, plans: plans, plansReady: true).plan(0)
        }
        precondition(cliTitle(cliRow, at: 123) == "Pro")
        precondition(cliTitle(cliRow, at: 1923) == "미확인")
        cliRow.codexPlan = "other"
        precondition(cliTitle(cliRow, at: 123) == "미확인")
        cliRow.codexPlan = nil
        precondition(cliTitle(cliRow, at: 123) == "미확인")
        precondition(mixed.withoutCLI().codex.count == 1)

        // Standalone Gemini row plan detection + durable override
        let gemTarget = mixed.planTarget(0, now: 123, revision: plans.revision)!
        let codexTarget = mixed.planTarget(1, now: 123, revision: plans.revision)!
        precondition(gemTarget.service == "Gemini" && gemTarget.durable)
        precondition(codexTarget.service == "Codex" && codexTarget.durable)
        func title(_ i: Int, _ time: Double = 123) -> String {
            Board(snapshot: mixed, now: time, currency: Currency(rate: nil, requested: false),
                  names: names, plans: plans, plansReady: true).plan(i)
        }
        precondition(title(0) == "AI Pro" && title(1) == "미확인")
        try plans.apply("AI Ultra", to: gemTarget, live: gemTarget, directory: directory)
        try plans.apply("Pro", to: codexTarget, live: codexTarget, directory: directory)
        let plansMode = (try FileManager.default.attributesOfItem(
            atPath: directory.appendingPathComponent("plans.json").path
        )[.posixPermissions] as? NSNumber)?.intValue
        precondition(plansMode == 0o600)
        precondition(title(0) == "AI Ultra (직접)" && title(1) == "Pro (직접)")
        precondition(title(1, 1923) == "미확인" && title(0, 122) == "미확인")
        plans.refresh()
        precondition(title(0) == "AI Ultra (직접)" && title(1) == "Pro (직접)")
        plans = PlanSettings.read(directory)
        precondition(title(0) == "AI Ultra (직접)" && title(1) == "Pro (직접)")
        let restoredCodex = mixed.planTarget(1, now: 123, revision: plans.revision)!
        let restoredGem = mixed.planTarget(0, now: 123, revision: plans.revision)!
        try plans.apply(nil, to: restoredCodex, live: restoredCodex, directory: directory)
        try plans.apply(nil, to: restoredGem, live: restoredGem, directory: directory)
        plans = PlanSettings.read(directory)
        precondition(title(0) == "AI Pro" && title(1) == "미확인")

        // Conflict / duplicate slot rejected
        gemRow.slot = 0
        let conflict = Snapshot(local: summary.local, codex: [row, gemRow], rows: [])
        precondition(conflict.planTarget(0, now: 123, revision: plans.revision) == nil)
        let switched = Snapshot(local: summary.local, codex: [gemRow], rows: [])
        let next = switched.planTarget(0, now: 123, revision: plans.revision)!
        precondition(plans.choice(next) == nil)
        do { try plans.apply("Plus", to: codexTarget, live: next, directory: directory); preconditionFailure() } catch {}
        do { try plans.apply("Pro", to: gemTarget, live: gemTarget, directory: directory); preconditionFailure() } catch {}

        try plans.addProfile("Claude", reserved: ["ABC123"], directory: directory)
        try plans.addProfile("Gemini", reserved: ["ABC123"], directory: directory)
        let personal = plans.profiles.first { $0.service == "Gemini" }!
        try plans.apply("AI Pro", to: personal, live: personal, directory: directory)
        plans = PlanSettings.read(directory)
        let restored = plans.profiles.first { $0.service == "Gemini" }!
        precondition(plans.choice(restored) == "AI Pro")
        try plans.apply(nil, to: restored, live: restored, directory: directory)
        precondition(plans.choice(restored) == nil)
        try plans.removeProfile(restored, directory: directory)
        precondition(PlanSettings.read(directory).profiles.count == 1)

        let encoded = try JSONEncoder().encode(summary)
        precondition(!encoded.contains(64))

        let xml = "<Envelope><Cube time='2026-01-01'><Cube currency='USD' rate='2'/><Cube currency='KRW' rate='2701'/></Cube></Envelope>"
        let rate = Rate.parse(Data(xml.utf8))
        precondition(rate?.won == 1350.5)
        precondition(Rate.parse(Data("<x/>".utf8)) == nil)
        precondition(Currency.read(directory).code == "USD")
        try Currency.toggle(directory)
        precondition(Currency.read(directory).requested && Currency.read(directory).code == "USD")
        try JSONEncoder().encode(rate).write(to: directory.appendingPathComponent("ecb.json"))
        let saved = Currency.read(directory)
        precondition(saved.code == "KRW" && saved.amount(1) == "₩1,351")
        precondition(saved.amount(0.00001) == "<₩1")
        try Currency.toggle(directory)
        precondition(Currency.read(directory).amount(1) == "$1.00")
        precondition(Currency.read(directory).rate == rate)
        let future = Snapshot(local: Money(at: 1120, day: 1, month: 2),
                              codex: [Row(at: 1120, short: nil, week: nil)], rows: [])
        precondition(future.today(1000, saved) == "—")
        precondition(future.today(1120, saved) == "₩1,351")
        precondition(future.today(1120, Currency.read(directory)) == "$1.00")
        precondition(future.today(2920, saved) == "—")
        let blocked = directory.appendingPathComponent("currency")
        do { try Currency.toggle(blocked); preconditionFailure() } catch {}
        do { try names.save(blocked); preconditionFailure() } catch {}
        precondition(Currency.read(directory).code == "USD")
        precondition(!fresh(1120, 1000) && !fresh(1120, 2920))

        let empty = Limit(left: 0, reset: 300)
        let earlier = Limit(left: 50, reset: 100)
        precondition(earlier.text(100) == "재측정 필요")
        precondition(empty.text(100).hasPrefix("0%"))
        precondition(empty.text(300) == "재측정 필요")
        precondition(!fresh(nil, 1) && !fresh(1, 1801) && fresh(1, 1800))
        precondition(Limit(left: 0.4, reset: nil).text(0) == "<1%  미정")
        precondition(Limit(left: 0, reset: nil).percentText() == "0%")
        precondition(Limit(left: -0.5, reset: nil).percentText() == "0%")
        precondition(Money(at: 0, day: 1, month: 2).value(1, 1800, .day) == "—")

        // 0% exhausted quota with future reset must stay visible after 30 minutes
        let exhausted = Limit(left: 0, reset: 10_000)
        precondition(QuotaDisplayState.resolve(limit: exhausted, at: 1_000, now: 5_000) == .measured(exhausted))
        precondition(QuotaDisplayState.resolve(limit: exhausted, at: 1_000, now: 10_000) == .expired)
        precondition(QuotaDisplayState.resolve(limit: exhausted, at: 1_000, now: 10_500) == .expired)
        precondition(QuotaDisplayState.resolve(limit: Limit(left: 0, reset: nil), at: 1_000, now: 5_000) == .stale)
        precondition(QuotaDisplayState.resolve(limit: Limit(left: 42, reset: 10_000), at: 1_000, now: 5_000) == .stale)
        precondition(QuotaDisplayState.resolve(limit: Limit(left: 42, reset: 10_000), at: 1_000, now: 2_000) == .measured(Limit(left: 42, reset: 10_000)))
        precondition(QuotaDisplayState.resolve(limit: nil, at: nil, now: 5_000) == .unconfirmed)
        precondition(QuotaDisplayState.resolve(limit: nil, at: 1_000, now: 2_000) == .unmeasured)
        precondition(QuotaDisplayState.resolve(limit: nil, at: 1_000, now: 5_000) == .stale)
        precondition(QuotaDisplayState.resolve(limit: exhausted, at: 6_000, now: 5_000) == .stale)
        precondition(QuotaDisplayState.expired.fallbackText == "재측정 필요" && QuotaDisplayState.stale.fallbackText == "오래됨")
        precondition(compactTokens(0) == "0 토큰" && compactTokens(45_200) == "45.2K 토큰" && compactTokens(1_250_000) == "1.25M 토큰")

        // Currency.toggleForUI
        let toggleDir = directory.appendingPathComponent("currency-toggle", isDirectory: true)
        try FileManager.default.createDirectory(at: toggleDir, withIntermediateDirectories: true)
        let t1 = try Currency.toggleForUI(toggleDir, isFetchingRate: false)
        precondition(t1.decision == .fetchRateForKRW && t1.currency.requested && !t1.currency.useWon)
        let t2 = try Currency.toggleForUI(toggleDir, isFetchingRate: true)
        precondition(t2.decision == .alreadyFetchingRate && t2.currency.requested && Currency.read(toggleDir).requested)
        let t3 = try Currency.toggleForUI(toggleDir, isFetchingRate: false)
        precondition(t3.decision == .fetchRateForKRW && t3.currency.requested && Currency.read(toggleDir).requested)
        try JSONEncoder().encode(rate).write(to: toggleDir.appendingPathComponent("ecb.json"))
        let t4 = try Currency.toggleForUI(toggleDir, isFetchingRate: false)
        precondition(t4.decision == .switchedToUSD && !t4.currency.requested && !t4.currency.useWon)
        let t5 = try Currency.toggleForUI(toggleDir, isFetchingRate: false)
        precondition(t5.decision == .switchedToKRW && t5.currency.requested && t5.currency.useWon)

        // ServiceSummary stale & midnight rollover behavior
        var seoulCal = Calendar(identifier: .gregorian)
        seoulCal.timeZone = TimeZone(identifier: "Asia/Seoul")!
        let beforeMidnight = ISO8601DateFormatter().date(from: "2026-12-10T14:55:00Z")!.timeIntervalSince1970
        let afterMidnight = ISO8601DateFormatter().date(from: "2026-12-10T15:05:00Z")!.timeIntervalSince1970
        let sum = ServiceSummary(connected: true, at: beforeMidnight, todayTokens: 500, monthTokens: 5000,
                                 todayCost: 0.25, monthCost: 2.50, todayCalls: 2, monthCalls: 12, recentModel: "Opus 5.5")
        let usd = Currency(rate: nil, requested: false)
        let sameDay = sum.cellDisplay(now: beforeMidnight + 60, period: .day, currency: usd, calendar: seoulCal)
        precondition(sameDay.primary == "500 토큰" && sameDay.secondary == "$0.25" && sameDay.highlighted)
        precondition(sum.claudeSubtitle(now: beforeMidnight + 60, calendar: seoulCal) == "오늘 2회 · 이번 달 12회")
        let rolledDay = sum.cellDisplay(now: afterMidnight, period: .day, currency: usd, calendar: seoulCal)
        let rolledMonth = sum.cellDisplay(now: afterMidnight, period: .month, currency: usd, calendar: seoulCal)
        precondition(rolledDay.primary == "—" && rolledDay.secondary == "오래됨" && !rolledDay.highlighted)
        precondition(rolledMonth.primary == "5,000 토큰" && rolledMonth.secondary == "$2.50")
        precondition(sum.claudeSubtitle(now: afterMidnight, calendar: seoulCal) == "이번 달 12회 응답")
        let staleCell = sum.cellDisplay(now: beforeMidnight + 3600, period: .month, currency: usd, calendar: seoulCal)
        precondition(staleCell.primary == "—" && staleCell.secondary == "오래됨" && !staleCell.highlighted)
        precondition(sum.claudeSubtitle(now: beforeMidnight + 3600, calendar: seoulCal) == "갱신 필요")
        precondition(sum.codexSubtitle(now: beforeMidnight + 3600, calendar: seoulCal) == "갱신 필요 · 한도 대기 중")

        let sum5h = ServiceSummary(connected: true, at: beforeMidnight, todayTokens: 500, monthTokens: 5000,
                                   todayCost: 0.25, monthCost: 2.50, todayCalls: 2, monthCalls: 12, recentModel: "Opus 5.5",
                                   fiveHourTokens: 300, fiveHourCost: 0.15, fiveHourCalls: 1)
        let fiveActive = sum5h.cellDisplay(now: afterMidnight, window: .fiveHour, currency: usd, calendar: seoulCal)
        precondition(fiveActive.primary == "300 토큰" && fiveActive.secondary == "$0.15" && fiveActive.highlighted)
        let fiveStale = sum5h.cellDisplay(now: beforeMidnight + 3600, window: .fiveHour, currency: usd, calendar: seoulCal)
        precondition(fiveStale.primary == "—" && fiveStale.secondary == "오래됨" && !fiveStale.highlighted)

        let dec31Late = ISO8601DateFormatter().date(from: "2026-12-31T14:55:00Z")!.timeIntervalSince1970
        let jan1Early = ISO8601DateFormatter().date(from: "2026-12-31T15:05:00Z")!.timeIntervalSince1970
        let monthRollSum = ServiceSummary(connected: true, at: dec31Late, todayTokens: 500, monthTokens: 5000,
                                          todayCost: 0.25, monthCost: 2.50, todayCalls: 2, monthCalls: 12, recentModel: "Opus 5.5",
                                          fiveHourTokens: 400, fiveHourCost: 0.20, fiveHourCalls: 4)
        precondition(monthRollSum.claudeSubtitle(now: jan1Early, calendar: seoulCal) == "최근 5시간 4회")
        precondition(monthRollSum.claudeSubtitle(now: dec31Late + 3600, calendar: seoulCal) == "갱신 필요")
        let freshMonthStart = ServiceSummary(connected: true, at: jan1Early, todayTokens: 0, monthTokens: 0,
                                             todayCost: nil, monthCost: nil, todayCalls: 0, monthCalls: 0, recentModel: "Opus 5.5",
                                             fiveHourTokens: 300, fiveHourCost: 0.15, fiveHourCalls: 3)
        precondition(freshMonthStart.claudeSubtitle(now: jan1Early + 60, calendar: seoulCal) == "최근 5시간 3회")

        // Session filtering and sorting checks across Claude, Codex, and Gemini (4 chips)
        precondition(SessionFilter.availableCases == [.all, .claude, .codex, .gemini])
        precondition(SessionProvider.gemini.label == "Gemini" && SessionProvider.gemini.brand == .gemini)
        let s1 = SessionRecord(id: "claude:a", provider: .claude, projectName: "alpha", model: "Opus 5.5", tokens: 1000, cost: 0.50, calls: 3, lastActiveAt: 1000)
        let s2 = SessionRecord(id: "codex:b", provider: .codex, projectName: "beta", model: "Astra 6.3", tokens: 5000, cost: 2.00, calls: 5, lastActiveAt: 900)
        let s3 = SessionRecord(id: "claude:c", provider: .claude, projectName: "gamma", model: nil, tokens: 9000, cost: nil, calls: 1, lastActiveAt: 1100)
        let s4 = SessionRecord(id: "gemini:d", provider: .gemini, projectName: "delta", model: "Gemini 2.5 Pro", tokens: 4000, cost: 1.25, calls: 4, lastActiveAt: 1050)
        let allS = [s1, s2, s3, s4]
        precondition(allS.filtered(.all, sortedBy: .recent).map(\.id) == ["claude:c", "gemini:d", "claude:a", "codex:b"])
        precondition(allS.filtered(.all, sortedBy: .cost).map(\.id) == ["codex:b", "gemini:d", "claude:a", "claude:c"])
        precondition(allS.filtered(.all, sortedBy: .cost, limit: 2).map(\.id) == ["codex:b", "gemini:d"])
        precondition(allS.filtered(.claude, sortedBy: .recent).map(\.id) == ["claude:c", "claude:a"])
        precondition(allS.filtered(.codex, sortedBy: .cost).map(\.id) == ["codex:b"])
        precondition(allS.filtered(.gemini, sortedBy: .recent).map(\.id) == ["gemini:d"])
        precondition(relativeStamp(1000, now: 1030) == "방금" && relativeStamp(1000, now: 1600) == "10분 전" && relativeStamp(1000, now: 8200) == "2시간 전")

        // Standalone 3-provider dynamic rows (Claude + Gemini + Codex, zero blank padding)
        let dynClaude = Row(at: 123, short: Limit(left: 75, reset: 500), week: Limit(left: 0, reset: 10_000),
                            claudePlan: "Pro", service: "Claude", sourceLabel: "Claude Code", generation: "g1", code: "A1B2C3")
        let dynGemini = Row(at: 123, short: Limit(left: 0, reset: 10_000), week: nil,
                            geminiPlan: "AI Pro", service: "Gemini", sourceLabel: "Gemini CLI", generation: "g2", code: "D4E5F6")
        let dynCodex = Row(at: 123, short: nil, week: Limit(left: 0, reset: 10_000),
                           cliSnapshot: true, codexPlan: "Pro", service: "Codex", slot: 0, generation: "g3", code: "G7H8J9")
        let dynSnap = Snapshot(local: Money(at: 123, day: 1.5, month: 10.0), codex: [dynCodex], rows: [dynClaude, dynGemini], sessions: allS)
        precondition(dynSnap.visibleIndices == [0, 1, 2])
        precondition(dynSnap.service(at: 0) == "Claude" && dynSnap.service(at: 1) == "Gemini" && dynSnap.service(at: 2) == "Codex")
        var dynNames = Names()
        dynNames.setAlias("내클로드", for: "g1")
        dynNames.setAlias("내제미나이", for: "g2")
        try dynNames.save(directory)
        let loadedDynNames = Names.read(directory)
        precondition(loadedDynNames.title(0, row: dynClaude) == "내클로드" && loadedDynNames.title(1, row: dynGemini) == "내제미나이")
        let dynBoard = Board(snapshot: dynSnap, now: 123, currency: usd, names: loadedDynNames, plans: PlanSettings(), plansReady: true)
        precondition(dynBoard.plan(0) == "Pro" && dynBoard.plan(1) == "AI Pro" && dynBoard.plan(2) == "Pro")

        // Optional TeamAI dynamic N Claude accounts + unregistered standalone Claude + TeamAI Gemini + Codex CLI
        var mergedRows: [Row?] = []
        for idx in 0..<6 {
            mergedRows.append(Row(
                at: 123,
                short: Limit(left: 70, reset: 500),
                week: Limit(left: idx == 1 ? 0 : 80, reset: 10_000),
                claudeTier: idx == 4 ? "Max" : (idx % 2 == 0 ? "Max5x" : nil), claudePlan: idx % 2 == 0 ? "Max" : "Pro", service: "Claude",
                generation: "team-\(idx)", code: "T\(idx)A2B3"
            ))
        }
        mergedRows.append(Row(
            at: 123, short: nil, week: Limit(left: 0, reset: 10_000),
            claudeTier: "Max", claudePlan: "Max", service: "Claude",
            generation: "team-6", code: "T6A2B3"
        ))
        mergedRows.append(Row(
            at: 123, short: Limit(left: 90, reset: 600), week: Limit(left: 60, reset: 12_000),
            claudePlan: "Pro", service: "Claude", sourceLabel: "Claude Code",
            generation: "solo-7", code: "S7C4D5"
        ))
        mergedRows.append(Row(
            at: 123, short: Limit(left: 85, reset: 700), week: Limit(left: 23, reset: 15_000),
            service: "Gemini", generation: "gem-models", code: "G7E8F9"
        ))
        let mergedSnap = Snapshot(local: Money(at: 123, day: 2.0, month: 20.0), codex: [dynCodex], rows: mergedRows, sessions: allS)
        precondition(mergedSnap.visibleIndices == Array(0..<10))
        for i in 0..<8 { precondition(mergedSnap.service(at: i) == "Claude") }
        precondition(mergedSnap.service(at: 8) == "Gemini" && mergedSnap.service(at: 9) == "Codex")
        var mergedNames = Names()
        mergedNames.setAlias("단독계정", for: "solo-7")
        mergedNames.setAlias("팀제미니", for: "gem-models")
        try mergedNames.save(directory)
        let loadedMergedNames = Names.read(directory)
        precondition(loadedMergedNames.title(7, row: mergedRows[7]) == "단독계정")
        precondition(loadedMergedNames.title(8, row: mergedRows[8]) == "팀제미니")
        let mergedBoard = Board(snapshot: mergedSnap, now: 123, currency: usd, names: loadedMergedNames, plans: PlanSettings(), plansReady: true)
        precondition(mergedBoard.plan(0) == "Max · 5×" && mergedBoard.plan(6) == "Max · 20×"
                     && mergedBoard.plan(7) == "Pro" && mergedBoard.plan(8) == "미확인" && mergedBoard.plan(9) == "Pro")
        precondition(QuotaDisplayState.resolve(limit: mergedRows[6]?.week, at: 123, now: 5_000) == .measured(Limit(left: 0, reset: 10_000)))

        let emptySnap = Snapshot(local: Money(at: 123, day: nil, month: nil), codex: [], rows: [])
        precondition(emptySnap.visibleIndices.isEmpty)

        let themeSuiteName = "local.theme." + UUID().uuidString
        let themeSuite = UserDefaults(suiteName: themeSuiteName)!
        defer { themeSuite.removePersistentDomain(forName: themeSuiteName) }
        precondition(ThemeMode.read(from: themeSuite) == .system)
        ThemeMode.dark.save(to: themeSuite)
        precondition(ThemeMode.read(from: themeSuite) == .dark)
        ThemeMode.light.save(to: themeSuite)
        precondition(ThemeMode.read(from: themeSuite) == .light)
        precondition(ServiceBrand.forService("Claude") == .claude && ServiceBrand.forService("Gemini") == .gemini && ServiceBrand.forService("Codex") == .codex)
        precondition(ServiceBrand.claude.hex(dark: false) == 0xD97757 && ServiceBrand.claude.hex(dark: true) == 0xE08667)
        precondition(ServiceBrand.codex.hex(dark: false) == 0x10A37F && ServiceBrand.codex.hex(dark: true) == 0x19C37D)
        precondition(ServiceBrand.gemini.hex(dark: false) == 0x4285F4 && ServiceBrand.gemini.hex(dark: true) == 0x60A5FA)
        precondition(ServiceBrand.isCriticalQuota(left: 0) && ServiceBrand.isCriticalQuota(left: 10) && !ServiceBrand.isCriticalQuota(left: 11))
        let darkPalette = ShadcnTheme(isDark: true)
        precondition(darkPalette.mutedHex == 0x18181B && darkPalette.secondaryHex == 0x18181B && darkPalette.borderHex == 0x27272A && darkPalette.mutedHex != darkPalette.borderHex)

        // --- BurnForecast unit tests ---
        let baseDate = ISO8601DateFormatter().date(from: "2026-12-22T03:00:00Z")! // 12:00 KST (Tue)
        let baseEpoch = baseDate.timeIntervalSince1970
        let reset5h = baseDate.addingTimeInterval(3 * 3600) // 15:00 KST (2h elapsed, 3h left -> ideal 60%)
        let measuredLimit5h = Limit(left: 50, reset: reset5h.timeIntervalSince1970)
        let measuredState5h = QuotaDisplayState.measured(measuredLimit5h)

        // 1. Ideal pace tick calculation & clamp
        let liveHistory5h = [
            QuotaSample(at: baseEpoch - 1800, rem: 65), // 30m ago: 65%
            QuotaSample(at: baseEpoch, rem: 50),        // now: 50% -> 15% / 0.5h = 30%/h
        ]
        let fLive = BurnForecast.compute(
            remainingPct: 50, resetAt: reset5h, windowSeconds: 18_000,
            measuredAt: baseDate, now: baseDate, displayState: measuredState5h, history: liveHistory5h
        )!
        precondition(abs((fLive.idealRemainingPct ?? -1) - 60.0) < 0.01)
        precondition(fLive.source == .live)
        precondition(abs((fLive.burnRatePerHour ?? 0) - 30.0) < 0.01)
        precondition(fLive.status == .danger) // ETA = 1.667h = 100m vs 180m left (<= 80% of 180m)
        precondition(fLive.rateText == "30.0%/시간")
        precondition(fLive.compactSummary(calendar: seoulCal) == "오늘 13:40 소진 예상")

        // 2. Under-1-hour ETA formats as "N분 뒤 소진 예상"
        let fastHistory = [
            QuotaSample(at: baseEpoch - 1200, rem: 35), // 20m ago: 35%
            QuotaSample(at: baseEpoch, rem: 15),        // now: 15% -> 60%/h -> ETA 15m
        ]
        let fSoon = BurnForecast.compute(
            remainingPct: 15, resetAt: reset5h, windowSeconds: 18_000,
            measuredAt: baseDate, now: baseDate,
            displayState: .measured(Limit(left: 15, reset: reset5h.timeIntervalSince1970)),
            history: fastHistory
        )!
        precondition(fSoon.status == .danger && fSoon.compactSummary(calendar: seoulCal) == "15분 뒤 소진 예상")

        // 3. Warning (exhausts before reset margin, but >1h away and >80% of remaining time)
        // Remaining time = 3h (180m), margin = 5m. ETA = 160m (2h40m): 160 < 175 and 160 > 144 (0.8*180) and > 60m.
        // Need rate = 50 / (160/60) = 18.75%/h -> over 30m deltaUsed = 9.375%
        let warnHistory = [
            QuotaSample(at: baseEpoch - 1800, rem: 59.375),
            QuotaSample(at: baseEpoch, rem: 50),
        ]
        let fWarn = BurnForecast.compute(
            remainingPct: 50, resetAt: reset5h, windowSeconds: 18_000,
            measuredAt: baseDate, now: baseDate, displayState: measuredState5h, history: warnHistory
        )!
        precondition(fWarn.source == .live && fWarn.status == .warning)
        precondition(fWarn.compactSummary(calendar: seoulCal) == "오늘 14:40 소진 예상")

        // 4. Comfortable (lasts past reset with projected remaining %)
        // 50% left, 3h left, burning 4%/h -> projected at reset = 38%
        let comfyHistory = [
            QuotaSample(at: baseEpoch - 3600, rem: 54),
            QuotaSample(at: baseEpoch, rem: 50),
        ]
        let fComfy = BurnForecast.compute(
            remainingPct: 50, resetAt: reset5h, windowSeconds: 18_000,
            measuredAt: baseDate, now: baseDate, displayState: measuredState5h, history: comfyHistory
        )!
        precondition(fComfy.source == .live && fComfy.status == .comfortable)
        precondition(abs((fComfy.projectedAtResetPct ?? -1) - 38.0) < 0.1)
        precondition(fComfy.compactSummary(calendar: seoulCal) == "초기화까지 여유 (~38%)")

        // 5. Recent 90m lookback preferred over older full-window points; falls back to full window when <10m in 90m
        let mixedLookback = [
            QuotaSample(at: baseEpoch - 6600, rem: 95), // 110m ago (outside 90m)
            QuotaSample(at: baseEpoch - 1800, rem: 60), // 30m ago (inside 90m)
            QuotaSample(at: baseEpoch, rem: 50),        // now -> recent slope = 20%/h
        ]
        let fRecentPref = BurnForecast.compute(
            remainingPct: 50, resetAt: reset5h, windowSeconds: 18_000,
            measuredAt: baseDate, now: baseDate, displayState: measuredState5h, history: mixedLookback
        )!
        precondition(fRecentPref.source == .live && abs((fRecentPref.burnRatePerHour ?? 0) - 20.0) < 0.01)

        let sparseRecent = [
            QuotaSample(at: baseEpoch - 6600, rem: 90), // 110m ago -> 40% over 110m
            QuotaSample(at: baseEpoch - 300, rem: 52),  // 5m ago (< 10m min span in 90m)
            QuotaSample(at: baseEpoch, rem: 50),
        ]
        let fFullFallback = BurnForecast.compute(
            remainingPct: 50, resetAt: reset5h, windowSeconds: 18_000,
            measuredAt: baseDate, now: baseDate, displayState: measuredState5h, history: sparseRecent
        )!
        precondition(fFullFallback.source == .live && abs((fFullFallback.burnRatePerHour ?? 0) - (40.0 / (6600.0 / 3600.0))) < 0.05)

        // 6. Mid-window reset/correction jump (+15% or more) isolates post-jump samples
        let jumpHistory = [
            QuotaSample(at: baseEpoch - 5400, rem: 20), // pre-jump
            QuotaSample(at: baseEpoch - 3600, rem: 90), // +70% jump!
            QuotaSample(at: baseEpoch, rem: 80),        // post-jump: 10%/h
        ]
        let fJump = BurnForecast.compute(
            remainingPct: 80, resetAt: reset5h, windowSeconds: 18_000,
            measuredAt: baseDate, now: baseDate,
            displayState: .measured(Limit(left: 80, reset: reset5h.timeIntervalSince1970)),
            history: jumpHistory
        )!
        precondition(fJump.source == .live && abs((fJump.burnRatePerHour ?? 0) - 10.0) < 0.01)
        precondition(fJump.sanitizedSamples.count == 2 && fJump.sanitizedSamples[0].rem == 90)

        // 7. Window-average fallback when only 1 snapshot exists
        let fWinAvg = BurnForecast.compute(
            remainingPct: 60, resetAt: reset5h, windowSeconds: 18_000,
            measuredAt: baseDate, now: baseDate,
            displayState: .measured(Limit(left: 60, reset: reset5h.timeIntervalSince1970)),
            history: [QuotaSample(at: baseEpoch, rem: 60)]
        )!
        // 2h elapsed, 40% used -> 20%/h -> ETA = 3h == resetAt -> within 5m margin -> comfortable (~0%)
        precondition(fWinAvg.source == .windowAverage && abs((fWinAvg.burnRatePerHour ?? 0) - 20.0) < 0.01)
        precondition(fWinAvg.status == .comfortable)

        // 8. Short elapsed / minimal usage anti-overestimation guards
        let freshReset5h = baseDate.addingTimeInterval(18_000 - 300) // only 5m elapsed (< 10m)
        let fTooShort = BurnForecast.compute(
            remainingPct: 90, resetAt: freshReset5h, windowSeconds: 18_000,
            measuredAt: baseDate, now: baseDate,
            displayState: .measured(Limit(left: 90, reset: freshReset5h.timeIntervalSince1970)),
            history: []
        )!
        precondition(fTooShort.status == .idle && fTooShort.source == .none && fTooShort.burnRatePerHour == nil)
        precondition(fTooShort.compactSummary(calendar: seoulCal) == "초기화까지 여유")

        let fUnused = BurnForecast.compute(
            remainingPct: 99.5, resetAt: reset5h, windowSeconds: 18_000,
            measuredAt: baseDate, now: baseDate,
            displayState: .measured(Limit(left: 99.5, reset: reset5h.timeIntervalSince1970)),
            history: []
        )!
        precondition(fUnused.status == .idle && fUnused.burnRatePerHour == nil && fUnused.compactSummary(calendar: seoulCal) == "여유")

        // 9. Weekly window: live rate in %/일 and Korean weekday ETA
        let reset7d = baseDate.addingTimeInterval(5 * 86_400) // 2 days elapsed, 5 days left
        let weekHist = [
            QuotaSample(at: baseEpoch - 43_200, rem: 60), // 12h ago: 60%
            QuotaSample(at: baseEpoch, rem: 48),          // now: 48% -> 1%/h = 24%/day -> ETA 48h (Thu 12:00 KST)
        ]
        let fWeek = BurnForecast.compute(
            remainingPct: 48, resetAt: reset7d, windowSeconds: 604_800,
            measuredAt: baseDate, now: baseDate,
            displayState: .measured(Limit(left: 48, reset: reset7d.timeIntervalSince1970)),
            history: weekHist
        )!
        precondition(fWeek.window == .weekly && fWeek.source == .live && fWeek.status == .danger)
        precondition(fWeek.rateText == "24.0%/일")
        precondition(fWeek.compactSummary(calendar: seoulCal) == "목 12:00 소진 예상")

        // 10. 0% exhausted quota keeps forecast even >30 min after measurement when reset is future
        let exhaustedAt = baseEpoch - 3600
        let exhaustedReset = baseEpoch + 4800 // 1h 20m left
        let fExhausted = BurnForecast.compute(
            limit: Limit(left: 0, reset: exhaustedReset),
            window: .fiveHour,
            measuredAt: exhaustedAt,
            now: baseEpoch,
            history: []
        )!
        precondition(fExhausted.status == .exhausted && fExhausted.remainingPct == 0)
        precondition(fExhausted.compactSummary(calendar: seoulCal) == "소진됨 · 1시간 20분 뒤 초기화")

        // 11. Stale, unconfirmed, unmeasured, expired, missing reset -> nil
        precondition(BurnForecast.compute(remainingPct: 50, resetAt: reset5h, windowSeconds: 18_000, measuredAt: baseDate, now: baseDate, displayState: .stale, history: liveHistory5h) == nil)
        precondition(BurnForecast.compute(remainingPct: 50, resetAt: reset5h, windowSeconds: 18_000, measuredAt: baseDate, now: baseDate, displayState: .unconfirmed, history: liveHistory5h) == nil)
        precondition(BurnForecast.compute(remainingPct: 50, resetAt: reset5h, windowSeconds: 18_000, measuredAt: baseDate, now: baseDate, displayState: .unmeasured, history: liveHistory5h) == nil)
        precondition(BurnForecast.compute(remainingPct: 50, resetAt: reset5h, windowSeconds: 18_000, measuredAt: baseDate, now: baseDate, displayState: .expired, history: liveHistory5h) == nil)
        precondition(BurnForecast.compute(remainingPct: 50, resetAt: nil, windowSeconds: 18_000, measuredAt: baseDate, now: baseDate, displayState: measuredState5h, history: liveHistory5h) == nil)
        precondition(BurnForecast.compute(remainingPct: 50, resetAt: baseDate, windowSeconds: 18_000, measuredAt: baseDate, now: baseDate, displayState: measuredState5h, history: liveHistory5h) == nil)
        precondition(BurnForecast.compute(remainingPct: .nan, resetAt: reset5h, windowSeconds: 18_000, measuredAt: baseDate, now: baseDate, displayState: measuredState5h, history: liveHistory5h) == nil)

        // 12. Boundary clamping (remaining > 100 or reset > windowSeconds) & Codable Row compatibility
        let overWindowReset = baseDate.addingTimeInterval(20_000)
        let fClamped = BurnForecast.compute(
            remainingPct: 120, resetAt: overWindowReset, windowSeconds: 18_000,
            measuredAt: baseDate, now: baseDate,
            displayState: .measured(Limit(left: 120, reset: overWindowReset.timeIntervalSince1970)),
            history: []
        )!
        precondition(fClamped.remainingPct == 100.0 && fClamped.idealRemainingPct == 100.0 && fClamped.status == .idle)

        let rowJson = #"{"at":1000,"short":{"left":70,"reset":19000},"shortHistory":[{"at":900,"rem":75},{"at":1000,"rem":70}]}"#
        let decodedRow = try JSONDecoder().decode(Row.self, from: Data(rowJson.utf8))
        precondition(decodedRow.shortHistory?.count == 2 && decodedRow.weekHistory == nil)

        // 13. [M2] Regression: 3 hours of continuous idle polling at 601s intervals must stay .idle (no false warning)
        let idleNow = baseDate.addingTimeInterval(3 * 3600) // 3h into 5h window
        let idleReset = baseDate.addingTimeInterval(5 * 3600) // 2h remaining
        var idleHist: [QuotaSample] = []
        var cursor = baseEpoch
        while cursor <= idleNow.timeIntervalSince1970 {
            idleHist.append(QuotaSample(at: cursor, rem: 40.0))
            cursor += 601.0
        }
        let fIdleLong = BurnForecast.compute(
            remainingPct: 40, resetAt: idleReset, windowSeconds: 18_000,
            measuredAt: idleNow, now: idleNow,
            displayState: .measured(Limit(left: 40, reset: idleReset.timeIntervalSince1970)),
            history: idleHist
        )!
        precondition(fIdleLong.status == .idle && fIdleLong.source == .none && fIdleLong.burnRatePerHour == nil)
        precondition(fIdleLong.compactSummary(calendar: seoulCal) == "초기화까지 여유")

        // 14. [L4] Regression: older measuredAt must exclude future history points and keep slope consistent
        let l4Measured = baseDate.addingTimeInterval(-600) // 10m before now
        let l4History = [
            QuotaSample(at: baseEpoch - 2400, rem: 80), // 30m before measuredAt
            QuotaSample(at: baseEpoch - 600, rem: 65),  // at measuredAt -> 15% over 30m = 30%/h
            QuotaSample(at: baseEpoch, rem: 40),        // future relative to measuredAt -> must be filtered out
        ]
        let fL4 = BurnForecast.compute(
            remainingPct: 65, resetAt: reset5h, windowSeconds: 18_000,
            measuredAt: l4Measured, now: baseDate,
            displayState: .measured(Limit(left: 65, reset: reset5h.timeIntervalSince1970)),
            history: l4History
        )!
        precondition(fL4.source == .live && abs((fL4.burnRatePerHour ?? 0) - 30.0) < 0.01)
        precondition(fL4.sanitizedSamples.allSatisfy { $0.at <= l4Measured.timeIntervalSince1970 })
        precondition(fL4.sanitizedSamples.last?.rem == 65.0)

        // 15. [L5] Regression: ETA 59m 40s (3580s) rounds to 60m -> must format as "오늘 HH:mm 소진 예상", never "60분 뒤 소진 예상"
        // Need rate such that remainingPct / rate * 3600 = 3580 -> with remainingPct = 50, rate = 50 * 3600 / 3580 = 50.27933%/h
        let rateFor3580s = 50.0 * 3600.0 / 3580.0
        let hist3580 = [
            QuotaSample(at: baseEpoch - 1800, rem: 50.0 + rateFor3580s * 0.5),
            QuotaSample(at: baseEpoch, rem: 50.0),
        ]
        let fBoundary60m = BurnForecast.compute(
            remainingPct: 50.0, resetAt: reset5h, windowSeconds: 18_000,
            measuredAt: baseDate, now: baseDate,
            displayState: measuredState5h,
            history: hist3580
        )!
        let boundaryText = fBoundary60m.compactSummary(calendar: seoulCal)
        precondition(!boundaryText.contains("60분 뒤"))
        precondition(boundaryText == "오늘 12:59 소진 예상")

        // 16. Orphaned alias reclamation after hash-salt loss + active duplicate alias rejection
        let orphanDir = directory.appendingPathComponent("orphan-aliases", isDirectory: true)
        try FileManager.default.createDirectory(at: orphanDir, withIntermediateDirectories: true)
        var aliasStore = Names()
        aliasStore.custom = [
            "old-gen-a": "메인",
            "orphan-b": "보조",
            "active-2": "업무",
        ]
        try aliasStore.save(orphanDir)
        let activeSet: Set<String> = ["new-gen-a", "active-2"]
        // Re-entering "메인" (held only by orphaned "old-gen-a") succeeds and reclaims the orphan
        precondition(aliasStore.setAlias("메인", for: "new-gen-a", activeGenerations: activeSet))
        precondition(aliasStore.custom?["old-gen-a"] == nil)
        precondition(aliasStore.custom?["new-gen-a"] == "메인")
        // Unrelated orphan "orphan-b" is preserved
        precondition(aliasStore.custom?["orphan-b"] == "보조")
        try aliasStore.save(orphanDir)
        let reloadedAliases = Names.read(orphanDir)
        precondition(reloadedAliases.custom?["new-gen-a"] == "메인" && reloadedAliases.custom?["old-gen-a"] == nil)

        // True duplicate against another currently active account ("active-2" holds "업무") MUST be rejected
        precondition(!aliasStore.setAlias("업무", for: "new-gen-a", activeGenerations: activeSet))
        precondition(aliasStore.custom?["new-gen-a"] == "메인" && aliasStore.custom?["active-2"] == "업무")

        // Re-saving same alias on same active generation succeeds
        precondition(aliasStore.setAlias("메인", for: "new-gen-a", activeGenerations: activeSet))
        try aliasStore.save(orphanDir)

        // Legacy positional labels/bindings orphan reclamation vs active conflict rejection
        var positional = Names()
        positional.labels = ["구별칭", "활성별칭"]
        positional.bindings = ["old-pos-gen", "active-pos-gen"]
        let posActive: Set<String> = ["new-pos-gen", "active-pos-gen"]
        precondition(!positional.setAlias("활성별칭", for: "new-pos-gen", activeGenerations: posActive))
        precondition(positional.labels[1] == "활성별칭")
        precondition(positional.setAlias("구별칭", for: "new-pos-gen", activeGenerations: posActive))
        precondition(positional.labels[0] == "" && positional.bindings?[0] == "")
        precondition(positional.custom?["new-pos-gen"] == "구별칭")
        try positional.save(orphanDir)

        // 17. SaltNotice JSON decoding, SaltNoticeState lifecycle, Board display & theme tokens
        let normalSnapJson = #"{"local":{"at":1000,"day":1.0,"month":2.0},"codex":[],"rows":[]}"#
        let normalSnap = try JSONDecoder().decode(Snapshot.self, from: Data(normalSnapJson.utf8))
        precondition(normalSnap.saltNotice == nil)
        let normalBoard = Board(snapshot: normalSnap, now: 1000, currency: usd, names: Names(), plansReady: true)
        precondition(normalBoard.displayedSaltNotice == nil)

        let recreatedJson = #"{"local":{"at":1000,"day":1.0,"month":2.0},"codex":[],"rows":[],"saltNotice":{"code":"recreated","persistent":true}}"#
        let recreatedSnap = try JSONDecoder().decode(Snapshot.self, from: Data(recreatedJson.utf8))
        precondition(recreatedSnap.saltNotice == SaltNotice(code: .recreated, persistent: true))
        precondition(recreatedSnap.saltNotice?.severity == .warning)
        precondition(recreatedSnap.saltNotice?.isDismissible == true && recreatedSnap.saltNotice?.persistencePaused == false)
        precondition(recreatedSnap.withoutCLI().saltNotice == recreatedSnap.saltNotice)

        let repairedJson = #"{"local":{"at":1000,"day":1.0,"month":2.0},"codex":[],"rows":[],"saltNotice":{"code":"permissions_repaired","persistent":true}}"#
        let repairedSnap = try JSONDecoder().decode(Snapshot.self, from: Data(repairedJson.utf8))
        precondition(repairedSnap.saltNotice == SaltNotice(code: .permissionsRepaired, persistent: true))
        precondition(repairedSnap.saltNotice?.severity == .info && repairedSnap.saltNotice?.isDismissible == true)
        precondition(repairedSnap.saltNotice?.title.contains("0600") == true)

        for rawCode in ["unsafe_permissions", "corrupt", "unsafe_owner", "symlink", "unreadable", "future_code"] {
            let errJson = "{\"local\":{\"at\":1000,\"day\":1.0,\"month\":2.0},\"codex\":[],\"rows\":[],\"saltNotice\":{\"code\":\"\(rawCode)\",\"persistent\":false}}"
            let errSnap = try JSONDecoder().decode(Snapshot.self, from: Data(errJson.utf8))
            guard let notice = errSnap.saltNotice else { preconditionFailure() }
            precondition(notice.severity == .error && !notice.isDismissible && notice.persistencePaused)
            precondition(!notice.title.isEmpty && !notice.detail.isEmpty)
            if rawCode == "future_code" {
                precondition(notice.code == .unknown)
            }
        }

        var noticeState = SaltNoticeState()
        precondition(noticeState.active == nil)
        // One-time recreated notice latches across subsequent nil refreshes until user dismisses
        noticeState.apply(SaltNotice(code: .recreated, persistent: true))
        precondition(noticeState.active?.code == .recreated)
        noticeState.apply(nil)
        precondition(noticeState.active?.code == .recreated)
        noticeState.dismiss()
        precondition(noticeState.active == nil)

        // Managed Board hides banner immediately when state is dismissed even if snapshot still carries saltNotice
        let dismissedManagedBoard = Board(
            snapshot: recreatedSnap, now: 1000, currency: usd, names: Names(), plansReady: true,
            saltNotice: noticeState.active, onDismissSaltNotice: {}
        )
        precondition(dismissedManagedBoard.displayedSaltNotice == nil)
        let unmanagedBoard = Board(snapshot: recreatedSnap, now: 1000, currency: usd, names: Names(), plansReady: true)
        precondition(unmanagedBoard.displayedSaltNotice?.code == .recreated)

        // Active error notice cannot be manually dismissed while broken, and auto-clears once fixed
        noticeState.apply(SaltNotice(code: .corrupt, persistent: false))
        precondition(noticeState.active?.code == .corrupt)
        noticeState.dismiss()
        precondition(noticeState.active?.code == .corrupt)
        noticeState.apply(nil)
        precondition(noticeState.active == nil)

        // Transition from error directly to recreated after user deletes corrupt file
        noticeState.apply(SaltNotice(code: .corrupt, persistent: false))
        noticeState.apply(SaltNotice(code: .recreated, persistent: true))
        precondition(noticeState.active?.code == .recreated)
        noticeState.dismiss()
        precondition(noticeState.active == nil)

        // Theme tokens and WCAG AA (>= 4.5:1) banner contrast checks for light and dark modes
        func wcagContrast(_ fgHex: UInt32, _ bgHex: UInt32) -> Double {
            func luminance(_ hex: UInt32) -> Double {
                func channel(_ shift: UInt32) -> Double {
                    let s = Double((hex >> shift) & 0xFF) / 255.0
                    return s <= 0.03928 ? s / 12.92 : pow((s + 0.055) / 1.055, 2.4)
                }
                return 0.2126 * channel(16) + 0.7152 * channel(8) + 0.0722 * channel(0)
            }
            let l1 = luminance(fgHex), l2 = luminance(bgHex)
            return (max(l1, l2) + 0.05) / (min(l1, l2) + 0.05)
        }
        let lightPalette = ShadcnTheme(isDark: false)
        precondition(lightPalette.destructiveForegroundHex == 0xB91C1C && lightPalette.destructiveSoftHex == 0xFEF2F2)
        precondition(lightPalette.warningSoft != darkPalette.warningSoft)
        precondition(lightPalette.infoSoft != darkPalette.infoSoft)
        precondition(lightPalette.destructiveSoft != darkPalette.destructiveSoft)
        for palette in [lightPalette, darkPalette] {
            precondition(wcagContrast(palette.destructiveForegroundHex, palette.destructiveSoftHex) >= 4.5)
            precondition(wcagContrast(palette.warningForegroundHex, palette.warningSoftHex) >= 4.5)
            precondition(wcagContrast(palette.infoForegroundHex, palette.infoSoftHex) >= 4.5)
        }
        precondition(wcagContrast(lightPalette.destructiveForegroundHex, lightPalette.destructiveSoftHex) >= 5.5)

        // 18. Snapshot.persistCache best-effort & persistencePaused protection
        let cacheDir = directory.appendingPathComponent("cache-policy", isDirectory: true)
        try FileManager.default.createDirectory(at: cacheDir, withIntermediateDirectories: true)
        let cacheFile = cacheDir.appendingPathComponent("summary.json")
        let healthyData = Data(normalSnapJson.utf8)
        Snapshot.persistCache(healthyData, for: normalSnap, to: cacheFile)
        precondition((try? Data(contentsOf: cacheFile)) == healthyData)
        let cacheMode = (try FileManager.default.attributesOfItem(atPath: cacheFile.path)[.posixPermissions] as? NSNumber)?.intValue
        precondition(cacheMode == 0o600)
        // persistencePaused snapshot must NOT overwrite existing summary.json cache
        let pausedSnapJson = #"{"local":{"at":2000,"day":9.0,"month":9.0},"codex":[],"rows":[],"saltNotice":{"code":"corrupt","persistent":false}}"#
        let pausedSnap = try JSONDecoder().decode(Snapshot.self, from: Data(pausedSnapJson.utf8))
        Snapshot.persistCache(Data(pausedSnapJson.utf8), for: pausedSnap, to: cacheFile)
        precondition((try? Data(contentsOf: cacheFile)) == healthyData)
        // nil URL or unwritable parent must be a silent no-op (never throw or discard decoded snapshot)
        Snapshot.persistCache(healthyData, for: normalSnap, to: nil)
        Snapshot.persistCache(healthyData, for: normalSnap, to: cacheDir.appendingPathComponent("missing-parent/summary.json"))

        // 19. persistencePaused blocks detected-account PlanSettings persistence while allowing manual profiles
        let pausedPlanDir = directory.appendingPathComponent("paused-plans", isDirectory: true)
        try FileManager.default.createDirectory(at: pausedPlanDir, withIntermediateDirectories: true)
        var pausedPlans = PlanSettings()
        let detectedGem = mixed.planTarget(0, now: 123, revision: pausedPlans.revision)!
        let detectedCodex = mixed.planTarget(1, now: 123, revision: pausedPlans.revision)!
        do {
            try pausedPlans.apply("AI Pro", to: detectedGem, live: detectedGem, directory: pausedPlanDir, persistencePaused: true)
            preconditionFailure()
        } catch {}
        do {
            try pausedPlans.apply("Pro", to: detectedCodex, live: detectedCodex, directory: pausedPlanDir, persistencePaused: true)
            preconditionFailure()
        } catch {}
        precondition(pausedPlans.choice(detectedGem) == nil && pausedPlans.choice(detectedCodex) == nil)
        precondition(!FileManager.default.fileExists(atPath: pausedPlanDir.appendingPathComponent("plans.json").path))
        // Manual profile (profile:*) does not depend on hash-salt and remains editable while persistencePaused == true
        try pausedPlans.addProfile("Claude", reserved: [], directory: pausedPlanDir)
        let manualProfile = pausedPlans.profiles[0]
        try pausedPlans.apply("Max", to: manualProfile, live: manualProfile, directory: pausedPlanDir, persistencePaused: true)
        let reloadedPausedPlans = PlanSettings.read(pausedPlanDir)
        let reloadedProfile = reloadedPausedPlans.profiles[0]
        precondition(reloadedPausedPlans.choice(reloadedProfile) == "Max")

        // 20. AccountListLayout: full expansion by default, safe scroll only when exceeding screen height
        // Typical desktop/laptop screen heights (1080pt & 1440pt): 1, 5, 8, 10 accounts expand fully without scroll
        for screenHeight in [CGFloat(1080), CGFloat(1440)] {
            for count in [1, 5, 8, 10] {
                let layout = AccountListLayout.resolve(
                    accountCount: count,
                    visibleScreenHeight: screenHeight
                )
                precondition(!layout.shouldScroll && layout.scrollViewportHeight == nil)
                precondition(layout.estimatedContentHeight <= layout.maxListHeight)
            }
        }
        // 10 and 12 accounts + 1 expanded burn-forecast drawer on 1440pt screen (and headless nil fallback): no scroll
        for screenHeight: CGFloat? in [1440, nil] {
            for count in [1, 5, 8, 10, 12] {
                let expanded = AccountListLayout.resolve(
                    accountCount: count,
                    hasExpandedDrawer: true,
                    visibleScreenHeight: screenHeight
                )
                precondition(!expanded.shouldScroll && expanded.scrollViewportHeight == nil)
            }
            // Even with saltNotice banner active, 12 accounts + 1 expanded drawer fits on 1440pt / default fallback
            let withBanner = AccountListLayout.resolve(
                accountCount: 12,
                hasExpandedDrawer: true,
                visibleScreenHeight: screenHeight,
                hasSaltNotice: true
            )
            precondition(!withBanner.shouldScroll && withBanner.scrollViewportHeight == nil)
        }
        // On 1080pt screen: 7 accounts + 1 drawer fits without scroll, while 10 accounts + 1 drawer safely switches to scroll
        let fit1080Drawer = AccountListLayout.resolve(
            accountCount: 7,
            hasExpandedDrawer: true,
            visibleScreenHeight: 1080
        )
        precondition(!fit1080Drawer.shouldScroll && fit1080Drawer.scrollViewportHeight == nil)
        let overflow1080Drawer = AccountListLayout.resolve(
            accountCount: 10,
            hasExpandedDrawer: true,
            visibleScreenHeight: 1080
        )
        precondition(overflow1080Drawer.shouldScroll && overflow1080Drawer.scrollViewportHeight == overflow1080Drawer.maxListHeight)
        precondition(overflow1080Drawer.maxListHeight + AccountListLayout.nonListChromeHeight + AccountListLayout.popoverScreenMargin <= 1080)

        // Extreme account count (30 accounts) triggers safe scroll within screen available height on all screens
        for screenHeight: CGFloat? in [1080, 1440, nil] {
            let extreme = AccountListLayout.resolve(
                accountCount: 30,
                visibleScreenHeight: screenHeight
            )
            precondition(extreme.shouldScroll)
            precondition(extreme.scrollViewportHeight == extreme.maxListHeight)
            let effectiveScreen = screenHeight ?? AccountListLayout.defaultVisibleScreenHeight
            precondition(extreme.maxListHeight <= effectiveScreen - AccountListLayout.nonListChromeHeight - AccountListLayout.popoverScreenMargin)
        }

        // Very small screen height (640pt): small list stays expanded, larger lists safely scroll inside available height
        let small2 = AccountListLayout.resolve(accountCount: 2, visibleScreenHeight: 640)
        precondition(!small2.shouldScroll && small2.scrollViewportHeight == nil)
        let small8 = AccountListLayout.resolve(accountCount: 8, visibleScreenHeight: 640)
        precondition(small8.shouldScroll && small8.scrollViewportHeight == small8.maxListHeight)
        precondition(small8.maxListHeight + AccountListLayout.nonListChromeHeight + AccountListLayout.popoverScreenMargin <= 640)
        // Very small screen (640pt) + saltNotice banner stays strictly inside screen bounds (no 120pt forced overflow)
        let smallBanner = AccountListLayout.resolve(accountCount: 8, visibleScreenHeight: 640, hasSaltNotice: true)
        precondition(smallBanner.shouldScroll && smallBanner.maxListHeight < AccountListLayout.minScrollHeight)
        precondition(smallBanner.maxListHeight >= AccountListLayout.absoluteMinScrollHeight)
        precondition(
            smallBanner.maxListHeight
                + AccountListLayout.nonListChromeHeight
                + AccountListLayout.saltNoticeBannerHeight
                <= 640 - AccountListLayout.popoverScreenMargin
        )
        // Extreme hypothetical tiny screen clamps safely to absoluteMinScrollHeight (never <= 0)
        let tinyScreen = AccountListLayout.resolve(accountCount: 8, visibleScreenHeight: 500, hasSaltNotice: true)
        precondition(tinyScreen.shouldScroll && tinyScreen.maxListHeight == AccountListLayout.absoluteMinScrollHeight)
        // Extra chrome height (e.g., Beta onboarding/summary cards) reduces available height proportionally
        let withExtra = AccountListLayout.resolve(
            accountCount: 8,
            visibleScreenHeight: 800,
            extraChromeHeight: AccountListLayout.betaOnboardingBannerHeight + AccountListLayout.betaSummaryHeaderHeight + AccountListLayout.betaSummaryRowHeight,
            rowExtraHeight: AccountListLayout.betaRowVerticalPaddingDelta
        )
        precondition(withExtra.shouldScroll)
        precondition(
            withExtra.maxListHeight
                + AccountListLayout.nonListChromeHeight
                + AccountListLayout.betaOnboardingBannerHeight
                + AccountListLayout.betaSummaryHeaderHeight
                + AccountListLayout.betaSummaryRowHeight
                <= 800 - AccountListLayout.popoverScreenMargin
        )

        // Invalid/non-positive screen heights fall back safely to defaultVisibleScreenHeight
        let defaultMax = AccountListLayout.availableListHeight(visibleScreenHeight: nil)
        precondition(AccountListLayout.availableListHeight(visibleScreenHeight: 0) == defaultMax)
        precondition(AccountListLayout.availableListHeight(visibleScreenHeight: -200) == defaultMax)
        precondition(AccountListLayout.availableListHeight(visibleScreenHeight: .nan) == defaultMax)
        precondition(AccountListLayout.availableListHeight(visibleScreenHeight: .infinity) == defaultMax)

        // Board.resolvedAccountListLayout end-to-end integration with real Snapshot rows
        func makeAccountRows(_ count: Int) -> [Row?] {
            (0..<count).map { idx in
                Row(
                    at: baseEpoch,
                    short: Limit(left: 55, reset: baseEpoch + 3 * 3600),
                    week: Limit(left: 70, reset: baseEpoch + 4 * 86_400),
                    claudeTier: "Max",
                    claudePlan: "Max",
                    service: "Claude",
                    generation: "acc-\(idx)",
                    code: String(format: "A%05d", idx),
                    shortHistory: [QuotaSample(at: baseEpoch - 1800, rem: 65), QuotaSample(at: baseEpoch, rem: 55)]
                )
            }
        }
        let snap10 = Snapshot(local: Money(at: baseEpoch, day: 2.0, month: 20.0), codex: [], rows: makeAccountRows(10))
        let board10Default = Board(snapshot: snap10, now: baseEpoch, currency: usd, names: Names(), plansReady: true)
        precondition(!board10Default.resolvedAccountListLayout().shouldScroll)
        precondition(!board10Default.resolvedAccountListLayout(expandedRowID: "acc-0").shouldScroll)
        let board10Small = Board(
            snapshot: snap10, now: baseEpoch, currency: usd, names: Names(), plansReady: true,
            availableScreenHeight: 640
        )
        precondition(board10Small.resolvedAccountListLayout().shouldScroll)
        let snap30 = Snapshot(local: Money(at: baseEpoch, day: 2.0, month: 20.0), codex: [], rows: makeAccountRows(30))
        let board30 = Board(
            snapshot: snap30, now: baseEpoch, currency: usd, names: Names(), plansReady: true,
            availableScreenHeight: 1440
        )
        let layout30 = board30.resolvedAccountListLayout()
        precondition(layout30.shouldScroll && layout30.scrollViewportHeight == layout30.maxListHeight)
    }
}
