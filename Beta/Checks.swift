import Foundation

@main enum Checks {
    static func main() throws {
        let fm = FileManager.default
        let dir = fm.temporaryDirectory.appendingPathComponent(UUID().uuidString)
        try fm.createDirectory(at: dir, withIntermediateDirectories: true)
        defer { try? fm.removeItem(at: dir) }
        let folder = dir.appendingPathComponent("sessions")
        try fm.createDirectory(at: folder, withIntermediateDirectories: false)
        let link = dir.appendingPathComponent("projects")
        try fm.createSymbolicLink(at: link, withDestinationURL: folder)
        precondition(Source.allCases == [.claude, .codex, .archive])
        precondition(Source.codex.accepts(folder) && !Source.claude.accepts(link) && !Source.codex.accepts(dir))
        let now = ISO8601DateFormatter().date(from:"2026-12-01T01:00:00Z")!
        let log = folder.appendingPathComponent("sample.jsonl")
        let scan = NativeScan(now: now)
        precondition(scan.money().day == nil)
        let codex = """
        {"type":"session_meta","payload":{"id":"fixture","creator_account_id":"fixture-owner"}}
        {"type":"turn_context","payload":{"model":"gpt-6.3-astra"}}
        {"type":"event_msg","timestamp":"2026-11-30T14:59:00Z","payload":{"type":"token_count","info":{"total_token_usage":{"total_tokens":110},"last_token_usage":null}}}
        {"type":"event_msg","timestamp":"2026-11-30T15:00:00Z","payload":{"type":"token_count","rate_limits":{"limit_id":"codex","account_id":"fixture-owner","plan_type":"pro","primary":{"window_minutes":300,"used_percent":12}},"info":{"total_token_usage":{"total_tokens":110},"last_token_usage":{"input_tokens":100,"output_tokens":10,"total_tokens":110,"cached_input_tokens":60}}}}
        """
        func event(_ session: String, _ stamp: String, _ total: String = "110") -> String {
            let lines = codex.components(separatedBy: "\n")
            return ([lines[0].replacingOccurrences(of: "fixture", with: session), lines[1],
                     lines[3].replacingOccurrences(of: "fixture-owner", with: session+"-owner")
                        .replacingOccurrences(of: "15:00:00Z", with: stamp)
                        .replacingOccurrences(of: #"total_token_usage":{"total_tokens":110"#,
                                              with: #"total_token_usage":{"total_tokens":"# + total)]
                    .joined(separator: "\n"))
        }
        func measured(_ records: [String]) throws -> Money {
            let reader = NativeScan(now: now)
            try records.joined(separator: "\n").write(to: log, atomically: true, encoding: .utf8)
            try reader.readLog(log, claude: false)
            return reader.money()
        }
        func verify(_ m: Money, _ calls: Int) {
            if calls == 0 {
                precondition(m.daily?.isEmpty == true && m.day == nil && m.month == nil)
            } else {
                precondition(m.daily == [ActivityGrid.key(now, calendar: .current):110*calls])
                precondition(m.day == m.month && abs((m.day ?? 0)-0.000744*Double(calls)) < 1e-10)
            }
        }
        let a = event("a","15:00:00.123111Z"), b = event("b","15:00:00.123222Z")
        let copy = event("copy","16:00:00.123111000+01:00")
        func remaining(_ records: [String]) throws -> Double? {
            let reader = NativeScan(now: now)
            try records.joined(separator: "\n").write(to: log, atomically: true, encoding: .utf8)
            try reader.readLog(log, claude: false)
            let snapshot = try reader.snapshot(directory: dir, manual: [])
            precondition(snapshot.rows.isEmpty && snapshot.codex.count == 1)
            return snapshot.codex[0].short?.left
        }
        let early = event("quota","15:00:00.123111000Z")
        let equivalent = event("quota","16:00:00.123111+01:00")
        func changed(_ record: String) -> String {
            record.replacingOccurrences(of: #""used_percent":12"#, with: #""used_percent":44"#)
        }
        let later = changed(event("quota","15:00:00.123111001Z"))
        for order in [[early,later], [later,early], [later,later,early,equivalent]] {
            let result = try remaining(order)
            precondition(result == 56)
        }
        let same = try remaining([early,equivalent,early])
        precondition(same == 88)
        for order in [[early,changed(equivalent),early], [changed(equivalent),early]] {
            let result = try remaining(order)
            precondition(result == nil)
        }
        let midnight = try remaining([changed(event("quota","15:00:01Z")),event("quota","15:00:00.999999999Z")])
        precondition(midnight == 56)
        let distinct = try measured([a,b])
        let large = try measured([event("large","15:00:00Z","10000000001")])
        print("Distinct and large-total tokens:", [distinct,large].map { $0.daily?.values.reduce(0,+) ?? 0 })
        verify(distinct, 2)
        verify(large, 1)
        verify(try measured([copy,b,a,a]), 2)
        verify(try measured([a,copy]), 1)
        verify(try measured([a,event("c","15:00:00.123111001Z")]), 2)
        let boundary = try measured([event("earlier","14:59:59.999999999Z"), event("later","15:00:00Z")])
        precondition(boundary.daily?.count == 2 && boundary.daily?.values.reduce(0,+) == 220)
        precondition(boundary.day == boundary.month && abs((boundary.day ?? 0)-0.000744) < 1e-10)
        precondition(Metric(now, nil, ["input_tokens":10_000_000_001, "output_tokens":0,
                                      "total_tokens":10_000_000_001], claude:false) == nil)
        for total in ["9999999999","10000000000",String(Int.max)] {
            verify(try measured([event("large","15:00:00Z",total)]), 1)
        }
        for invalid in ["true","null","0","-1","110.5","110.0","9223372036854775808"] {
            verify(try measured([event("invalid","15:00:00Z",invalid)]), 0)
        }
        let base = event("large","14:59:59.999999Z","10000000001")
            .replacingOccurrences(of: "2026-11-30", with: "2026-08-01")
        verify(try measured([base,event("large","15:00:00Z","10000000001")]), 0)
        verify(try measured([base,event("large","15:00:00Z","10000000111")]), 1)
        try codex.write(to: log, atomically: true, encoding: .utf8)
        try scan.readLog(log, claude: false)
        precondition(scan.money().daily?.isEmpty == true)
        let growth = codex.components(separatedBy: "\n").last!.replacingOccurrences(of:"15:00",with:"15:01")
            .replacingOccurrences(of:#"total_token_usage":{"total_tokens":110"#,with:#"total_token_usage":{"total_tokens":220"#)
        try (codex+"\n"+growth).write(to: log, atomically: true, encoding: .utf8)
        for _ in 0..<2 { try scan.readLog(log, claude: false) }
        let claude = #"{"timestamp":"2026-12-01T00:00:00Z","type":"assistant","message":{"id":"fixture-message","model":"unknown","usage":{"input_tokens":1,"output_tokens":2,"cache_read_input_tokens":3,"cache_creation_input_tokens":4}}}"#
        try claude.write(to: log, atomically: true, encoding: .utf8)
        for _ in 0..<2 { try scan.readLog(log, claude: true) }
        let m = scan.money()
        precondition(m.daily == [ActivityGrid.key(now,calendar:.current):120])
        precondition(m.day == m.month && abs((m.day ?? 0)-0.000744) < 1e-10)
        let first = try scan.snapshot(directory: dir, manual: [])
        let second = try scan.snapshot(directory: dir, manual: [])
        precondition(first.rows.isEmpty && second.rows.isEmpty)
        precondition(first.codex.first?.short?.left == 88 && first.codex.first?.code == second.codex.first?.code)
        var plans = PlanSettings()
        let direct = first.planTarget(0, now: first.codex[0].at!, revision: plans.revision)!
        let at = first.codex[0].at!
        func plan(_ snapshot: Snapshot, _ time: Double) -> String {
            Board(snapshot: snapshot, now: time, currency: Currency(rate:nil,requested:false),
                  names: Names(), plans: plans, plansReady:true).plan(0)
        }
        precondition(plan(first,at) == "미확인")
        try plans.apply("Pro", to: direct, live: direct, directory: dir)
        plans = PlanSettings.read(dir)
        precondition(plan(second,at) == "Pro (직접)" && plan(second,at+1800) == "미확인")
        let switched = NativeScan(now:now)
        try event("other","15:00:00Z").write(to:log,atomically:true,encoding:.utf8)
        try switched.readLog(log,claude:false)
        let another = try switched.snapshot(directory:dir,manual:[])
        precondition(plan(another,at) == "미확인")
        func snapshot(_ records: [String]) throws -> Snapshot {
            let reader = NativeScan(now:now)
            try records.joined(separator:"\n").write(to:log,atomically:true,encoding:.utf8)
            try reader.readLog(log,claude:false)
            return try reader.snapshot(directory:dir,manual:[])
        }
        let original = event("fixture","15:00:00Z")
        let resumed = changed(event("fixture","15:00:01Z","220").components(separatedBy:"\n").last!)
        let anonymous = resumed.replacingOccurrences(of: #""account_id":"fixture-owner","#, with:"")
        let taggedSource = resumed.replacingOccurrences(of: #""type":"token_count""#,
                                                        with: #""type":"token_count","usage_source":"custom""#)
        for creator in ["fixture-owner","other-owner","   "] {
            let start = original.replacingOccurrences(of: #""creator_account_id":"fixture-owner""#,
                with: "\"creator_account_id\":\"" + creator + "\"")
            let mixed = try snapshot([start,anonymous,anonymous])
            verify(mixed.local,2)
            precondition(mixed.codex.count == 2 && mixed.codex[0].short?.left == 88)
            precondition(plan(mixed,at+1) == "Pro (직접)")
            let row = mixed.codex[1]
            precondition(row.short?.left == 56 && row.accountUnverified == true && row.generation == nil)
            precondition(mixed.planTarget(1,now:at+1,revision:plans.revision) == nil)
            let direct = try snapshot([start,resumed.replacingOccurrences(of:"fixture-owner",with:"other-owner")])
            verify(direct.local,2)
            precondition(direct.codex.count == 2 && Set(direct.codex.compactMap(\.generation)).count == 2)
            let withTag = try snapshot([start,taggedSource])
            verify(withTag.local,2)
            precondition(withTag.codex.count == 1 && withTag.codex[0].short?.left == 56)
            let unknown = try snapshot([start.replacingOccurrences(of: #""account_id":"fixture-owner","#,with:""),anonymous])
            verify(unknown.local,2)
            precondition(unknown.codex.count == 1 && unknown.codex[0].short?.left == 56)
            precondition(plan(unknown,at+1) == "미확인")
        }
        // Identical copies across sessions deduplicate to a single counted event regardless of order.
        for session in ["fixture","copy"] {
            let replica = original.replacingOccurrences(of: #""id":"fixture""#, with:"\"id\":\"" + session + "\"")
            for order in [[original,replica],[replica,original]] {
                let deduped = try snapshot(order)
                verify(deduped.local,1)
                precondition(deduped.codex.count == 1 && deduped.codex[0].short?.left == 88)
                let increase = event(session,"15:00:02Z","220")
                verify(try snapshot(order + [increase]).local,2)
                verify(try snapshot(order + [event(session,"15:00:02Z","111")]).local,1)
            }
        }
        // Duplicate cumulative totals at a later timestamp never double-count; new totals do.
        let laterSameTotal = original.components(separatedBy:"\n").last!
            .replacingOccurrences(of:"15:00:00Z",with:"15:00:02Z")
        verify(try snapshot([original,laterSameTotal]).local,1)
        let increase = event("fixture","15:00:03Z","330")
        verify(try snapshot([original,resumed,increase]).local,3)
        let bTarget = another.planTarget(0,now:at,revision:plans.revision)!
        try plans.apply("Plus",to:bTarget,live:bTarget,directory:dir)
        let otherOwner = try snapshot([original,resumed.replacingOccurrences(of:"fixture-owner",with:"another-owner")])
        precondition(otherOwner.codex.count == 2)
        let noAccount = event("separate","15:00:01Z").replacingOccurrences(of: #""account_id":"separate-owner","#,with:"")
        let separated = try snapshot([original,noAccount])
        verify(separated.local,2)
        precondition(separated.codex.contains { $0.accountUnverified == true })
        let conflict = try snapshot([original.replacingOccurrences(of: #""rate_limits":"#,
                                        with: #""account_id":"conflict","rate_limits":"#)])
        precondition(conflict.codex[0].accountUnverified == true)
        for days in [84,85] {
            let previous = Calendar.current.date(byAdding:.day,value:-days,to:now)!
            let old = original.replacingOccurrences(of:"2026-11-30T15:00:00Z",
                                                    with:ISO8601DateFormatter().string(from:previous))
            for total in ["110","111","220"] {
                let replay = event("fixture","15:00:01Z",total).replacingOccurrences(of: #""account_id":"fixture-owner","#, with:"")
                for order in [[old,replay],[replay,old]] {
                    verify(try measured(order),total == "220" ? 1 : 0)
                }
            }
        }
        let restoredTarget = second.planTarget(0,now:at,revision:plans.revision)!
        try plans.apply(nil,to:restoredTarget,live:restoredTarget,directory:dir)
        precondition(plan(second,at) == "미확인")
        precondition(!PlanTarget(revision:plans.revision,service:"Gemini",generation:"anonymous").durable)
        // Missing creator evidence must never mint a shared, persistent plan identity.
        func unidentified(_ id: String, _ creator: String, blankSession: Bool = false) throws -> Snapshot {
            let reader = NativeScan(now: now)
            let record = event(id,"15:00:00Z")
                .replacingOccurrences(of: id+"-owner", with: creator)
                .replacingOccurrences(of: "\"" + id + "\"", with: blankSession ? "\"   \"" : "\"" + id + "\"")
            try record.write(to:log, atomically:true, encoding:.utf8)
            try reader.readLog(log, claude:false)
            return try reader.snapshot(directory:dir,manual:[])
        }
        let unknownA = try unidentified("alpha","   ")
        let unknownB = try unidentified("bravo","   ")
        if let target = unknownA.planTarget(0, now:at, revision:plans.revision) {
            try plans.apply("Pro", to:target, live:target, directory:dir)
            plans = PlanSettings.read(dir)
        }
        let inherited = plan(unknownB,at) == "Pro (직접)"
        print("Unknown creator rows and inherited plan:", unknownA.codex.count, unknownB.codex.count, inherited)
        precondition(unknownA.codex.first?.accountUnverified == true && unknownB.codex.first?.generation == nil && !inherited)
        verify(unknownA.local, 1)
        verify(unknownB.local, 1)
        for blank in ["", #"\t\n"#, "\u{3000}"] {
            let candidate = try unidentified("charlie",blank)
            precondition(candidate.codex.first?.accountUnverified == true)
        }
        let missingSession = try unidentified("delta","valid",blankSession:true)
        precondition(missingSession.codex.isEmpty)
        verify(missingSession.local, 0)
        let registry = try String(contentsOf:dir.appendingPathComponent("beta-codes.json"),encoding:.utf8)
        precondition(!registry.contains("fixture"))

        // --- Default path pre-navigation & real home helper checks ---
        let realHome = RealHome.directory()
        precondition(realHome.path.hasPrefix("/") && !realHome.path.contains("/Library/Containers/"))
        let customHome = RealHome.directory(
            passwdPath: { "/Users/example-user" },
            fallback: { URL(fileURLWithPath: "/Users/example-user/Library/Containers/sandbox/Data", isDirectory: true) }
        )
        precondition(customHome.path == "/Users/example-user")
        let fallbackHome = RealHome.directory(
            passwdPath: { "relative/invalid" },
            fallback: { dir }
        )
        precondition(fallbackHome.standardizedFileURL == dir.standardizedFileURL)

        let pathHome = dir.appendingPathComponent("path-home", isDirectory: true)
        try fm.createDirectory(at: pathHome, withIntermediateDirectories: true)
        // Missing everything -> falls back to home
        precondition(Source.claude.defaultDirectory(home: pathHome) == pathHome.standardizedFileURL)
        precondition(Source.codex.defaultDirectory(home: pathHome) == pathHome.standardizedFileURL)
        precondition(Source.archive.defaultDirectory(home: pathHome) == pathHome.standardizedFileURL)
        // Parent exists, leaf missing -> falls back to parent
        let pathClaudeParent = pathHome.appendingPathComponent(".claude", isDirectory: true)
        let pathCodexParent = pathHome.appendingPathComponent(".codex", isDirectory: true)
        try fm.createDirectory(at: pathClaudeParent, withIntermediateDirectories: true)
        try fm.createDirectory(at: pathCodexParent, withIntermediateDirectories: true)
        precondition(Source.claude.defaultDirectory(home: pathHome) == pathClaudeParent.standardizedFileURL)
        precondition(Source.codex.defaultDirectory(home: pathHome) == pathCodexParent.standardizedFileURL)
        precondition(Source.archive.defaultDirectory(home: pathHome) == pathCodexParent.standardizedFileURL)
        // Symlink leaf is skipped and falls back to parent
        let symProjectsTarget = dir.appendingPathComponent("sym-projects-target", isDirectory: true)
        try fm.createDirectory(at: symProjectsTarget, withIntermediateDirectories: true)
        let pathClaudeProjects = pathClaudeParent.appendingPathComponent("projects", isDirectory: true)
        try fm.createSymbolicLink(at: pathClaudeProjects, withDestinationURL: symProjectsTarget)
        precondition(Source.claude.defaultDirectory(home: pathHome) == pathClaudeParent.standardizedFileURL)
        try fm.removeItem(at: pathClaudeProjects)
        // Real leaf directories exist -> navigates directly to leaf
        let pathCodexSessions = pathCodexParent.appendingPathComponent("sessions", isDirectory: true)
        let pathCodexArchive = pathCodexParent.appendingPathComponent("archived_sessions", isDirectory: true)
        try fm.createDirectory(at: pathClaudeProjects, withIntermediateDirectories: true)
        try fm.createDirectory(at: pathCodexSessions, withIntermediateDirectories: true)
        try fm.createDirectory(at: pathCodexArchive, withIntermediateDirectories: true)
        precondition(Source.claude.defaultDirectory(home: pathHome) == pathClaudeProjects.standardizedFileURL)
        precondition(Source.codex.defaultDirectory(home: pathHome) == pathCodexSessions.standardizedFileURL)
        precondition(Source.archive.defaultDirectory(home: pathHome) == pathCodexArchive.standardizedFileURL)
        // Intermediate symlink (.claude -> target containing projects) must fall back to home, never traverse
        let intermediateHome = dir.appendingPathComponent("intermediate-symlink-home", isDirectory: true)
        let intermediateTarget = dir.appendingPathComponent("intermediate-target", isDirectory: true)
        try fm.createDirectory(at: intermediateHome, withIntermediateDirectories: true)
        try fm.createDirectory(at: intermediateTarget.appendingPathComponent("projects", isDirectory: true), withIntermediateDirectories: true)
        try fm.createSymbolicLink(at: intermediateHome.appendingPathComponent(".claude"), withDestinationURL: intermediateTarget)
        precondition(Source.claude.defaultDirectory(home: intermediateHome) == intermediateHome.standardizedFileURL)

        // Circular symlink (ELOOP) must classify as .nonDirectory and fall back safely
        let loopHome = dir.appendingPathComponent("loop-home", isDirectory: true)
        try fm.createDirectory(at: loopHome, withIntermediateDirectories: true)
        let loopA = loopHome.appendingPathComponent(".claude")
        let loopB = loopHome.appendingPathComponent(".loop-b")
        try fm.createSymbolicLink(at: loopA, withDestinationURL: loopB)
        try fm.createSymbolicLink(at: loopB, withDestinationURL: loopA)
        precondition(RealHome.probe(loopA) == .nonDirectory)
        precondition(RealHome.probe(loopA.appendingPathComponent("projects", isDirectory: true)) == .nonDirectory)
        precondition(Source.claude.defaultDirectory(home: loopHome) == loopHome.standardizedFileURL)

        // Sandbox EPERM/EACCES (.inaccessible) preserves exact leaf URL for Powerbox
        let sandboxHome = URL(fileURLWithPath: "/Users/sandboxed-user", isDirectory: true)
        var sandboxProbed = [String]()
        let sandboxResolved = Source.claude.defaultDirectory(home: sandboxHome) { url in
            sandboxProbed.append(url.lastPathComponent)
            return .inaccessible
        }
        precondition(sandboxProbed == [".claude", "projects"])
        precondition(sandboxResolved
            == sandboxHome.appendingPathComponent(".claude", isDirectory: true).appendingPathComponent("projects", isDirectory: true).standardizedFileURL)
        precondition(Source.codex.defaultDirectory(home: sandboxHome, probe: { _ in .inaccessible })
            == sandboxHome.appendingPathComponent(".codex", isDirectory: true).appendingPathComponent("sessions", isDirectory: true).standardizedFileURL)
        precondition(Source.archive.defaultDirectory(home: sandboxHome, probe: { _ in .inaccessible })
            == sandboxHome.appendingPathComponent(".codex", isDirectory: true).appendingPathComponent("archived_sessions", isDirectory: true).standardizedFileURL)

        // --- Individual folder connection, Claude summary, Codex 0% exhausted & privacy isolation checks ---
        let mockHome = dir.appendingPathComponent("mock-home", isDirectory: true)
        let mockClaudeDir = mockHome.appendingPathComponent(".claude", isDirectory: true).appendingPathComponent("projects", isDirectory: true)
        let mockCodexDir = mockHome.appendingPathComponent(".codex", isDirectory: true).appendingPathComponent("sessions", isDirectory: true)
        let mockArchiveDir = mockHome.appendingPathComponent(".codex", isDirectory: true).appendingPathComponent("archived_sessions", isDirectory: true)
        let mockSshDir = mockHome.appendingPathComponent(".ssh", isDirectory: true)
        try fm.createDirectory(at: mockClaudeDir.appendingPathComponent("projA", isDirectory: true), withIntermediateDirectories: true)
        try fm.createDirectory(at: mockCodexDir.appendingPathComponent("2026", isDirectory: true), withIntermediateDirectories: true)
        try fm.createDirectory(at: mockArchiveDir.appendingPathComponent("2026", isDirectory: true), withIntermediateDirectories: true)
        try fm.createDirectory(at: mockSshDir, withIntermediateDirectories: true)

        func claudeLine(id: String, input: Int, model: String = "claude-opus-5-5", stamp: String = "2026-12-01T00:00:00Z") -> String {
            #"{"timestamp":""# + stamp + #"","type":"assistant","message":{"id":""# + id + #"","model":""# + model + #"","usage":{"input_tokens":"# + String(input) + #","output_tokens":0,"cache_read_input_tokens":0,"cache_creation_input_tokens":0}}}"#
        }
        // Legitimate logs: Claude=100 (Opus 5.5, priced $0.0004), Codex=110, Archive=110 (total=320)
        try claudeLine(id: "home-claude", input: 100, model: "claude-opus-5-5")
            .write(to: mockClaudeDir.appendingPathComponent("projA/run.jsonl"), atomically: true, encoding: .utf8)
        try event("home-codex", "15:00:00Z")
            .write(to: mockCodexDir.appendingPathComponent("2026/s1.jsonl"), atomically: true, encoding: .utf8)
        try event("home-archive", "15:00:01Z")
            .write(to: mockArchiveDir.appendingPathComponent("2026/a1.jsonl"), atomically: true, encoding: .utf8)

        // Unrelated dummy credentials, secrets, hidden JSONLs, and symlinks must never be read
        let credFile = mockHome.appendingPathComponent(".claude/credentials.json")
        let credContent = #"{"secret_token":"must-never-be-read"}"#
        try credContent.write(to: credFile, atomically: true, encoding: .utf8)
        try "PRIVATE-KEY".write(to: mockSshDir.appendingPathComponent("id_rsa"), atomically: true, encoding: .utf8)
        try claudeLine(id: "hidden-inside-projects", input: 777)
            .write(to: mockClaudeDir.appendingPathComponent(".hidden.jsonl"), atomically: true, encoding: .utf8)
        let secretTargetDir = dir.appendingPathComponent("external-secret", isDirectory: true)
        try fm.createDirectory(at: secretTargetDir, withIntermediateDirectories: true)
        let secretLog = secretTargetDir.appendingPathComponent("linked.jsonl")
        try claudeLine(id: "symlinked-file", input: 666).write(to: secretLog, atomically: true, encoding: .utf8)
        try fm.createSymbolicLink(at: mockClaudeDir.appendingPathComponent("symlink.jsonl"), withDestinationURL: secretLog)
        try fm.createSymbolicLink(at: mockClaudeDir.appendingPathComponent("symdir"), withDestinationURL: secretTargetDir)

        let stateDir = dir.appendingPathComponent("beta-state", isDirectory: true)
        try fm.createDirectory(at: stateDir, withIntermediateDirectories: true)
        let sourceMap: [Source: URL] = [.claude: mockClaudeDir, .codex: mockCodexDir, .archive: mockArchiveDir]
        let (allSnap, allStatus) = NativeScan.collect(
            now: now, directory: stateDir, manual: [],
            individualSources: [.claude, .codex, .archive],
            accessSource: { source, read in try read(sourceMap[source]!) }
        )
        precondition(allSnap != nil && allStatus == "10분마다 갱신")
        precondition(allSnap?.rows.isEmpty == true)
        precondition(allSnap?.local.daily?.values.reduce(0, +) == 320)
        // Verify Claude Code ServiceSummary (tokens, cost, calls, allowlisted model label)
        let claudeSum = allSnap?.claude
        precondition(claudeSum?.connected == true)
        precondition(claudeSum?.todayTokens == 100 && claudeSum?.monthTokens == 100)
        precondition(claudeSum?.todayCalls == 1 && claudeSum?.monthCalls == 1)
        precondition(claudeSum?.recentModel == "Opus 5.5")
        precondition(abs((claudeSum?.todayCost ?? 0) - 0.0004) < 1e-10)
        precondition(allSnap?.codexSummary?.connected == true && allSnap?.codexSummary?.todayTokens == 220)
        // Unknown arbitrary model string must NEVER leak raw text into recentModel
        precondition(Metric.label(for: "private-secret-model-xyz", claude: true) == nil)
        precondition(Metric.label(for: "claude-sonnet-5-5", claude: true) == "Sonnet 5.5")
        precondition(Metric.label(for: "gpt-6.3-astra", claude: false) == "Astra 6.3")
        let priced: [String: Any] = ["input_tokens": 100, "output_tokens": 10, "cache_read_input_tokens": 20,
                                     "cache_creation_input_tokens": 9,
                                     "cache_creation": ["ephemeral_1h_input_tokens": 4, "ephemeral_5m_input_tokens": 5]]
        for (model, label, micros) in [("claude-fable-5-2", "Fable 5.2", 1318.0),
                                       ("claude-opus-5-6", "Opus 5.6", 661.0),
                                       ("claude-sonnet-5-6", "Sonnet 5.6", 330.5)] {
            let metric = Metric(Date(timeIntervalSince1970: 0), model, priced, claude: true)
            precondition(metric?.modelLabel == label)
            precondition(abs((metric?.cost ?? 0) - micros / 1e6) < 1e-12)
        }

        // Verify 0% exhausted Codex weekly quota across month boundary (observed >30m ago, future reset)
        let exhaustedDir = dir.appendingPathComponent("exhausted-codex/sessions", isDirectory: true)
        try fm.createDirectory(at: exhaustedDir, withIntermediateDirectories: true)
        let futureReset = Int(now.addingTimeInterval(5 * 86400).timeIntervalSince1970)
        let exhaustedLog = """
        {"type":"session_meta","payload":{"id":"ex-session"}}
        {"type":"turn_context","payload":{"model":"gpt-6.3-astra"}}
        {"type":"event_msg","timestamp":"2026-11-30T10:00:00Z","payload":{"type":"token_count","rate_limits":{"limit_id":"codex","account_id":"ex-owner","secondary":{"window_minutes":10080,"used_percent":100,"resets_at":\(futureReset)}},"info":{"total_token_usage":{"total_tokens":110},"last_token_usage":{"input_tokens":100,"output_tokens":10,"total_tokens":110,"cached_input_tokens":60}}}}
        """
        try exhaustedLog.write(to: exhaustedDir.appendingPathComponent("ex.jsonl"), atomically: true, encoding: .utf8)
        let (exSnap, exStatus) = NativeScan.collect(
            now: now, directory: stateDir, manual: [],
            individualSources: [.codex],
            accessSource: { _, read in try read(exhaustedDir) }
        )
        precondition(exSnap != nil && exStatus == "10분마다 갱신")
        precondition(exSnap?.claude == nil && exSnap?.rows.isEmpty == true)
        precondition(exSnap?.codex.count == 1)
        let exRow = exSnap!.codex[0]
        precondition(exRow.week?.left == 0 && exRow.week?.reset == Double(futureReset))
        // Observation was 15 hours before `now` (> 30 min), yet 0% exhausted + future reset MUST remain .measured!
        let nowEpoch = now.timeIntervalSince1970
        precondition(!fresh(exRow.at, nowEpoch))
        precondition(QuotaDisplayState.resolve(limit: exRow.week, at: exRow.at, now: nowEpoch) == .measured(exRow.week!))
        // Once reset time arrives (reset <= now), it MUST become .expired ("재측정 필요")!
        precondition(QuotaDisplayState.resolve(limit: exRow.week, at: exRow.at, now: Double(futureReset)) == .expired)
        precondition(QuotaDisplayState.resolve(limit: exRow.week, at: exRow.at, now: Double(futureReset) + 60) == .expired)
        // Non-exhausted (>0%) or reset == nil after 30 min must remain .stale ("오래됨")
        precondition(QuotaDisplayState.resolve(limit: Limit(left: 25, reset: Double(futureReset)), at: exRow.at, now: nowEpoch) == .stale)
        precondition(QuotaDisplayState.resolve(limit: Limit(left: 0, reset: nil), at: exRow.at, now: nowEpoch) == .stale)

        // Disconnection bookmark cleanup & re-aggregation (originals untouched)
        let suiteName = "beta.test." + UUID().uuidString
        let suite = UserDefaults(suiteName: suiteName)!
        defer { suite.removePersistentDomain(forName: suiteName) }
        suite.set(Data([4, 5, 6]), forKey: Source.claude.key)
        precondition(Source.claude.isSelected(in: suite) && Source.hasAnyConnection(in: suite))
        let (claudeOnlySnap, claudeOnlyStatus) = NativeScan.collect(
            now: now, directory: stateDir, manual: [],
            individualSources: Source.allCases.filter { $0.isSelected(in: suite) },
            accessSource: { source, read in
                precondition(source == .claude)
                try read(mockClaudeDir)
            }
        )
        precondition(claudeOnlySnap != nil && claudeOnlyStatus == "10분마다 갱신")
        precondition(claudeOnlySnap?.local.daily?.values.reduce(0, +) == 100)
        precondition(claudeOnlySnap?.claude?.connected == true && claudeOnlySnap?.codexSummary == nil)
        Source.claude.clear(in: suite)
        precondition(!Source.hasAnyConnection(in: suite))
        let (noneSnap, noneStatus) = NativeScan.collect(
            now: now, directory: stateDir, manual: [],
            individualSources: Source.allCases.filter { $0.isSelected(in: suite) },
            accessSource: { _, _ in preconditionFailure("No source should be accessed") }
        )
        precondition(noneSnap == nil && noneStatus.contains("폴더를 연결"))
        // Original files still intact
        precondition(fm.fileExists(atPath: mockClaudeDir.appendingPathComponent("projA/run.jsonl").path))
        let credAfterDisconnect = try String(contentsOf: credFile, encoding: .utf8)
        precondition(credAfterDisconnect == credContent)

        // Duplicate Codex session across .codex/sessions and .codex/archived_sessions must be counted once
        let dupHome = dir.appendingPathComponent("dup-codex-home", isDirectory: true)
        let dupSessions = dupHome.appendingPathComponent(".codex", isDirectory: true).appendingPathComponent("sessions", isDirectory: true)
        let dupArchived = dupHome.appendingPathComponent(".codex", isDirectory: true).appendingPathComponent("archived_sessions", isDirectory: true)
        try fm.createDirectory(at: dupSessions, withIntermediateDirectories: true)
        try fm.createDirectory(at: dupArchived, withIntermediateDirectories: true)
        let sharedCodexSession = event("shared-codex", "15:00:05Z")
        try sharedCodexSession.write(to: dupSessions.appendingPathComponent("s.jsonl"), atomically: true, encoding: .utf8)
        try sharedCodexSession.write(to: dupArchived.appendingPathComponent("s.jsonl"), atomically: true, encoding: .utf8)
        let (dupSnap, dupStatus) = NativeScan.collect(
            now: now, directory: stateDir, manual: [],
            individualSources: [.codex, .archive],
            accessSource: { source, read in
                try read(source == .codex ? dupSessions : dupArchived)
            }
        )
        precondition(dupSnap != nil && dupStatus == "10분마다 갱신")
        precondition(dupSnap?.local.daily?.values.reduce(0, +) == 110)

        // Stale folder bookmark reports re-selection needed and must NOT mark failed folder as connected
        let (staleSnap, staleStatus) = NativeScan.collect(
            now: now, directory: stateDir, manual: [],
            individualSources: [.claude],
            accessSource: { _, _ in throw CocoaError(.fileReadNoPermission) }
        )
        precondition(staleSnap == nil && staleStatus.contains("재선택 필요") && staleStatus.contains(Source.claude.title))

        // Mixed success + folder enumeration failure: failed source must NOT have connected == true
        let nonexistentDir = dir.appendingPathComponent("does-not-exist/projects", isDirectory: true)
        let (partialFailSnap, partialFailStatus) = NativeScan.collect(
            now: now, directory: stateDir, manual: [],
            individualSources: [.claude, .codex],
            accessSource: { source, read in
                try read(source == .claude ? nonexistentDir : mockCodexDir)
            }
        )
        precondition(partialFailSnap != nil && partialFailStatus.contains("재선택 필요") && partialFailStatus.contains(Source.claude.title))
        precondition(partialFailSnap?.claude == nil && partialFailSnap?.codexSummary?.connected == true)

        // Currency.toggleForUI offline retry & in-flight guard checks
        let currencyDir = dir.appendingPathComponent("beta-currency-toggle", isDirectory: true)
        try fm.createDirectory(at: currencyDir, withIntermediateDirectories: true)
        let ct1 = try Currency.toggleForUI(currencyDir, isFetchingRate: false)
        precondition(ct1.decision == .fetchRateForKRW && ct1.currency.requested && !ct1.currency.useWon)
        let ct2 = try Currency.toggleForUI(currencyDir, isFetchingRate: true)
        precondition(ct2.decision == .alreadyFetchingRate && Currency.read(currencyDir).requested)
        let ct3 = try Currency.toggleForUI(currencyDir, isFetchingRate: false)
        precondition(ct3.decision == .fetchRateForKRW && Currency.read(currencyDir).requested)

        // ServiceSummary stale & midnight rollover checks
        var kst = Calendar(identifier: .gregorian)
        kst.timeZone = TimeZone(identifier: "Asia/Seoul")!
        let preMid = ISO8601DateFormatter().date(from: "2026-12-10T14:55:00Z")!.timeIntervalSince1970
        let postMid = ISO8601DateFormatter().date(from: "2026-12-10T15:05:00Z")!.timeIntervalSince1970
        let summaryFixture = ServiceSummary(connected: true, at: preMid, todayTokens: 200, monthTokens: 1200,
                                            todayCost: nil, monthCost: 0.5, todayCalls: 1, monthCalls: 5, recentModel: "Sonnet 5.5")
        let usdOnly = Currency(rate: nil, requested: false)
        precondition(summaryFixture.cellDisplay(now: preMid + 30, period: .day, currency: usdOnly, calendar: kst).secondary == "단가 미지원")
        precondition(summaryFixture.cellDisplay(now: postMid, period: .day, currency: usdOnly, calendar: kst).secondary == "오래됨")
        precondition(summaryFixture.claudeSubtitle(now: postMid, calendar: kst) == "이번 달 5회 응답")
        precondition(summaryFixture.claudeSubtitle(now: preMid + 2000, calendar: kst) == "갱신 필요")
        precondition(summaryFixture.codexSubtitle(now: preMid + 2000, calendar: kst) == "갱신 필요 · 한도 대기 중")

        // --- Claude Code rolling 5-hour window tests (cross-midnight, exact boundary, dedup) ---
        let rollNow = ISO8601DateFormatter().date(from: "2026-12-01T16:00:00Z")! // 2026-12-02 01:00 KST
        let rollDir = dir.appendingPathComponent("roll-claude/projects", isDirectory: true)
        let rollSub = rollDir.appendingPathComponent("-Users-exampleuser-workspace-projects-demo-proj", isDirectory: true)
        try fm.createDirectory(at: rollSub, withIntermediateDirectories: true)
        func claudeEvent(id: String, session: String, cwd: String?, input: Int, model: String, stamp: String) -> String {
            let cwdField = cwd.map { #","cwd":""# + $0 + #"""# } ?? ""
            return #"{"timestamp":""# + stamp + #"","sessionId":""# + session + #"""# + cwdField
                + #","type":"assistant","message":{"id":""# + id + #"","model":""# + model
                + #"","usage":{"input_tokens":"# + String(input)
                + #","output_tokens":0,"cache_read_input_tokens":0,"cache_creation_input_tokens":0}}}"#
        }
        // Events relative to rollNow (2026-12-02 01:00 KST = 2026-12-01T16:00:00Z):
        // 1) Previous calendar day 20:00 KST (11:00Z) = exact 5h boundary -> INCLUDED in 5h, NOT in today!
        // 2) Previous calendar day 19:59:59 KST (10:59:59Z) = 5h + 1s ago -> EXCLUDED from 5h!
        // 3) Today 00:30 KST (15:30Z) = 30m ago, duplicated twice with same message id -> counted ONCE!
        let rollLines = [
            claudeEvent(id: "m-exact-5h", session: "s-roll", cwd: "/Users/exampleuser/work/alpha-app", input: 1000, model: "claude-opus-5-5", stamp: "2026-12-01T11:00:00Z"),
            claudeEvent(id: "m-past-5h", session: "s-roll", cwd: "/Users/exampleuser/work/alpha-app", input: 2000, model: "claude-opus-5-5", stamp: "2026-12-01T10:59:59Z"),
            claudeEvent(id: "m-today", session: "s-roll", cwd: "/Users/exampleuser/work/alpha-app", input: 500, model: "claude-sonnet-5-5", stamp: "2026-12-01T15:30:00Z"),
            claudeEvent(id: "m-today", session: "s-roll", cwd: "/Users/exampleuser/work/alpha-app", input: 500, model: "claude-sonnet-5-5", stamp: "2026-12-01T15:30:00Z"),
        ]
        try rollLines.joined(separator: "\n").write(to: rollSub.appendingPathComponent("s-roll.jsonl"), atomically: true, encoding: .utf8)
        let (rollSnap, rollStatus) = NativeScan.collect(
            now: rollNow, directory: stateDir, manual: [],
            individualSources: [.claude],
            accessSource: { _, read in try read(rollDir) }
        )
        precondition(rollSnap != nil && rollStatus == "10분마다 갱신")
        let rollClaude = rollSnap!.claude!
        // 5h window = 1000 (prev day 20:00 KST) + 500 (today 00:30 KST, deduped) = 1500 tokens, 2 calls
        precondition(rollClaude.fiveHourTokens == 1500 && rollClaude.fiveHourCalls == 2)
        // Cost: 1000 * 4/1e6 (0.004) + 500 * 2/1e6 (0.001) = 0.005
        precondition(abs((rollClaude.fiveHourCost ?? 0) - 0.005) < 1e-10)
        // Today (2026-12-02 KST) = 500 tokens, 1 call; Month (Dec 2026) = 3500 tokens, 3 calls
        precondition(rollClaude.todayTokens == 500 && rollClaude.todayCalls == 1)
        precondition(rollClaude.monthTokens == 3500 && rollClaude.monthCalls == 3)
        // Verify 5h cellDisplay active while fresh and stale after 30m
        precondition(rollClaude.cellDisplay(now: rollNow.timeIntervalSince1970 + 60, window: .fiveHour, currency: usdOnly, calendar: kst).primary == "1,500 토큰")
        precondition(rollClaude.cellDisplay(now: rollNow.timeIntervalSince1970 + 2000, window: .fiveHour, currency: usdOnly, calendar: kst).secondary == "오래됨")

        // --- Session sanitizer privacy & project name extraction tests ---
        precondition(SessionSanitizer.fromCWD("/Users/exampleuser/workspace/projects/demo-app", currentUser: "exampleuser") == "demo-app")
        precondition(SessionSanitizer.fromCWD("/Users/exampleuser", currentUser: "exampleuser") == nil)
        precondition(SessionSanitizer.fromCWD("/", currentUser: "exampleuser") == nil)
        precondition(SessionSanitizer.fromCWD("/Users/exampleuser/.claude", currentUser: "exampleuser") == nil)
        precondition(SessionSanitizer.fromCWD("/Users/exampleuser/a@b.com", currentUser: "exampleuser") == nil)
        // APFS /System/Volumes/Data/Users/... & -System-Volumes-Data-Users-...
        precondition(SessionSanitizer.fromCWD("/System/Volumes/Data/Users/otheruser", currentUser: "exampleuser") == nil)
        precondition(SessionSanitizer.fromCWD("/System/Volumes/Data/Users/otheruser/projects/my-app", currentUser: "exampleuser") == "my-app")
        precondition(SessionSanitizer.fromCWD("/System/Volumes/Data/Users/otheruser/otheruser-app", currentUser: "exampleuser") == nil)
        precondition(SessionSanitizer.fromClaudeDir("-System-Volumes-Data-Users-otheruser", currentUser: "exampleuser") == nil)
        precondition(SessionSanitizer.fromClaudeDir("-System-Volumes-Data-Users-otheruser-projects-my-app", currentUser: "exampleuser") == "my-app")
        // Hyphenated and dotted usernames ("john-doe", "john.doe")
        precondition(SessionSanitizer.fromCWD("/Users/john.doe/john-doe-repo", currentUser: "john.doe") == nil)
        precondition(SessionSanitizer.fromCWD("/Users/john-doe/projects/my-app", currentUser: "john-doe") == "my-app")
        precondition(SessionSanitizer.fromClaudeDir("-Users-john-doe-projects-my-app", currentUser: "john.doe") == "my-app")
        precondition(SessionSanitizer.fromClaudeDir("-Users-john-doe", currentUser: "john.doe") == nil)
        precondition(SessionSanitizer.fromClaudeDir("-Users-john-doe-john-doe-repo", currentUser: "john.doe") == nil)
        precondition(SessionSanitizer.sanitizeCandidate("john-doe-repo", blockedUsers: ["john.doe"]) == nil)
        precondition(SessionSanitizer.sanitizeCandidate("my-john.doe-tool", blockedUsers: ["john-doe"]) == nil)
        // Single hidden folders under home & bare encoded paths
        precondition(SessionSanitizer.fromClaudeDir("-Users-exampleuser--ssh", currentUser: "exampleuser") == nil)
        precondition(SessionSanitizer.fromClaudeDir("-Users-exampleuser--claude", currentUser: "exampleuser") == nil)
        precondition(SessionSanitizer.fromClaudeDir("-Users-exampleuser--github", currentUser: "exampleuser") == nil)
        precondition(SessionSanitizer.fromClaudeDir("-Users-exampleuser--github-repos-builder", currentUser: "exampleuser") == "builder")
        precondition(SessionSanitizer.fromClaudeDir("-Users", currentUser: "exampleuser") == nil)
        precondition(SessionSanitizer.fromClaudeDir("-tmp-secret-dir", currentUser: "exampleuser") == nil)
        precondition(SessionSanitizer.fromClaudeDir("-Users-exampleuser-workspace-projects-demo-app", currentUser: "exampleuser") == "demo-app")
        precondition(SessionSanitizer.fromClaudeDir("-Users-exampleuser", currentUser: "exampleuser") == nil)
        precondition(SessionSanitizer.fromClaudeDir("projA", currentUser: "exampleuser") == "projA")
        let fallbackProj = SessionSanitizer.projectName(cwd: "/Users/exampleuser", dirName: "-Users-exampleuser", sessionHash: "abcdef1234567890", currentUser: "exampleuser")
        precondition(fallbackProj == "세션 abcdef12")

        // --- Multi-provider sessions, Codex sessions+archive dedup, 30d/50-cap, filter/sort & disconnect tests ---
        let sessBase = dir.appendingPathComponent("sess-test", isDirectory: true)
        let sClaudeDir = sessBase.appendingPathComponent("claude/projects", isDirectory: true)
        let sClaudeSub1 = sClaudeDir.appendingPathComponent("-Users-exampleuser-projects-web-portal", isDirectory: true)
        let sClaudeSub2 = sClaudeDir.appendingPathComponent("-Users-exampleuser", isDirectory: true)
        let sCodexDir = sessBase.appendingPathComponent("codex/sessions", isDirectory: true)
        let sArchiveDir = sessBase.appendingPathComponent("codex/archived_sessions", isDirectory: true)
        try fm.createDirectory(at: sClaudeSub1, withIntermediateDirectories: true)
        try fm.createDirectory(at: sClaudeSub2, withIntermediateDirectories: true)
        try fm.createDirectory(at: sCodexDir, withIntermediateDirectories: true)
        try fm.createDirectory(at: sArchiveDir, withIntermediateDirectories: true)

        // Claude session 1: from dirName (no cwd), 2 calls within 30d, plus 1 old session 35 days ago (must be excluded from sessions!)
        try [
            claudeEvent(id: "c-s1-1", session: "claude-s1", cwd: nil, input: 10000, model: "claude-opus-5-5", stamp: "2026-12-01T15:00:00Z"),
            claudeEvent(id: "c-s1-2", session: "claude-s1", cwd: nil, input: 5000, model: "claude-opus-5-5", stamp: "2026-12-01T15:10:00Z"),
            claudeEvent(id: "c-old", session: "claude-old", cwd: "/Users/exampleuser/work/old-proj", input: 9999, model: "claude-opus-5-5", stamp: "2026-10-25T10:00:00Z"),
        ].joined(separator: "\n").write(to: sClaudeSub1.appendingPathComponent("s1.jsonl"), atomically: true, encoding: .utf8)
        // Claude session 2: home dir only (must NOT expose username, must fall back to "세션 <8-char>")
        try claudeEvent(id: "c-s2-1", session: "claude-s2", cwd: "/Users/exampleuser", input: 500, model: "unknown-private", stamp: "2026-12-01T14:00:00Z")
            .write(to: sClaudeSub2.appendingPathComponent("s2.jsonl"), atomically: true, encoding: .utf8)

        // Codex session duplicated identically in BOTH sessions/ and archived_sessions/ (must count ONCE!)
        let dupCodexText = """
        {"type":"session_meta","payload":{"id":"codex-dup-session","cwd":"/Users/exampleuser/repos/backend-api"}}
        {"type":"turn_context","payload":{"model":"gpt-6.3-astra"}}
        {"type":"event_msg","timestamp":"2026-12-01T15:20:00Z","payload":{"type":"token_count","info":{"total_token_usage":{"total_tokens":1100},"last_token_usage":{"input_tokens":1000,"output_tokens":100,"total_tokens":1100,"cached_input_tokens":0}}}}
        """
        try dupCodexText.write(to: sCodexDir.appendingPathComponent("dup.jsonl"), atomically: true, encoding: .utf8)
        try dupCodexText.write(to: sArchiveDir.appendingPathComponent("dup.jsonl"), atomically: true, encoding: .utf8)

        let sMap: [Source: URL] = [.claude: sClaudeDir, .codex: sCodexDir, .archive: sArchiveDir]
        let (sessSnap, sessStatus) = NativeScan.collect(
            now: rollNow, directory: stateDir, manual: [],
            individualSources: [.claude, .codex, .archive],
            accessSource: { src, read in try read(sMap[src]!) }
        )
        precondition(sessSnap != nil && sessStatus == "10분마다 갱신")
        let records = sessSnap?.sessions ?? []
        precondition(records.count == 3) // claude-s1, claude-s2, codex-dup-session (claude-old >30d excluded!)
        // Verify zero path/username leaks in encoded snapshot
        let encodedSess = String(data: try JSONEncoder().encode(sessSnap!), encoding: .utf8)!
        precondition(!encodedSess.contains("/Users/") && !encodedSess.contains("exampleuser") && !encodedSess.contains("unknown-private"))
        // Verify Codex dedup across sessions + archived_sessions: 1100 tokens, 1 call (NOT 2200 / 2!)
        let codexRec = records.first { $0.provider == .codex }!
        precondition(codexRec.projectName == "backend-api" && codexRec.tokens == 1100 && codexRec.calls == 1 && codexRec.model == "Astra 6.3")
        // Verify Claude session 1 from dirName
        let claudeRec1 = records.first { $0.projectName == "web-portal" }!
        precondition(claudeRec1.provider == .claude && claudeRec1.tokens == 15000 && claudeRec1.calls == 2 && claudeRec1.model == "Opus 5.5")
        precondition(abs((claudeRec1.cost ?? 0) - 0.06) < 1e-10)
        // Verify Claude session 2 home fallback (no username!)
        let claudeRec2 = records.first { $0.provider == .claude && $0.projectName != "web-portal" }!
        precondition(claudeRec2.projectName.hasPrefix("세션 ") && claudeRec2.cost == nil)
        // Verify sorting & filtering
        let byRecent = records.filtered(.all, sortedBy: .recent)
        precondition(byRecent.map(\.projectName) == ["backend-api", "web-portal", claudeRec2.projectName])
        let byCost = records.filtered(.all, sortedBy: .cost)
        // claudeRec1 cost = $0.06, codexRec cost = (1000*8 + 100*40)/1e6 = $0.012, claudeRec2 cost = nil
        precondition(byCost.map(\.projectName) == ["web-portal", "backend-api", claudeRec2.projectName])
        precondition(records.filtered(.claude, sortedBy: .recent).count == 2)
        precondition(records.filtered(.codex, sortedBy: .recent).count == 1)

        // Verify disconnecting Claude removes Claude sessions immediately while keeping Codex sessions
        let (codexOnlySnap, _) = NativeScan.collect(
            now: rollNow, directory: stateDir, manual: [],
            individualSources: [.codex, .archive],
            accessSource: { src, read in try read(sMap[src]!) }
        )
        precondition(codexOnlySnap?.sessions?.count == 1 && codexOnlySnap?.sessions?.first?.provider == .codex)

        // Verify 50-session display cap is applied AFTER filter & sort (never truncating older high-cost or other-provider sessions!)
        let capDir = dir.appendingPathComponent("cap-claude/projects", isDirectory: true)
        let capSub = capDir.appendingPathComponent("cap-proj", isDirectory: true)
        try fm.createDirectory(at: capSub, withIntermediateDirectories: true)
        var capLines = [String]()
        let iso = ISO8601DateFormatter()
        // 50 recent small-cost Claude sessions + 1 high-cost session 12 days ago
        for i in 0..<50 {
            let t = iso.string(from: rollNow.addingTimeInterval(Double(-60 * (i + 1))))
            capLines.append(claudeEvent(id: "cap-\(i)", session: "cap-sess-\(i)", cwd: "/tmp/proj-\(i)", input: 100, model: "claude-sonnet-5-5", stamp: t))
        }
        let twelveDaysAgo = iso.string(from: rollNow.addingTimeInterval(-12 * 86400))
        capLines.append(claudeEvent(id: "cap-whale", session: "cap-whale-sess", cwd: "/tmp/high-cost-proj", input: 5_000_000, model: "claude-opus-5-5", stamp: twelveDaysAgo))
        try capLines.joined(separator: "\n").write(to: capSub.appendingPathComponent("all.jsonl"), atomically: true, encoding: .utf8)
        let (capSnap, _) = NativeScan.collect(
            now: rollNow, directory: stateDir, manual: [],
            individualSources: [.claude],
            accessSource: { _, read in try read(capDir) }
        )
        let capAll = capSnap?.sessions ?? []
        precondition(capAll.count == 51)
        let capByRecent50 = capAll.filtered(.all, sortedBy: .recent, limit: 50)
        precondition(capByRecent50.count == 50 && capByRecent50.first?.projectName == "proj-0" && capByRecent50.last?.projectName == "proj-49")
        let capByCost50 = capAll.filtered(.all, sortedBy: .cost, limit: 50)
        precondition(capByCost50.count == 50 && capByCost50.first?.projectName == "high-cost-proj")

        // 50 recent Codex sessions + 1 Claude session 6 days ago -> Claude filter MUST find the Claude session!
        let mixClaudeDir = dir.appendingPathComponent("mix-cap/claude/projects", isDirectory: true)
        let mixClaudeSub = mixClaudeDir.appendingPathComponent("mix-c", isDirectory: true)
        let mixCodexDir = dir.appendingPathComponent("mix-cap/codex/sessions", isDirectory: true)
        try fm.createDirectory(at: mixClaudeSub, withIntermediateDirectories: true)
        try fm.createDirectory(at: mixCodexDir, withIntermediateDirectories: true)
        let sixDaysAgo = iso.string(from: rollNow.addingTimeInterval(-6 * 86400))
        try claudeEvent(id: "mix-c1", session: "mix-claude-sess", cwd: "/tmp/older-claude", input: 2000, model: "claude-opus-5-5", stamp: sixDaysAgo)
            .write(to: mixClaudeSub.appendingPathComponent("c.jsonl"), atomically: true, encoding: .utf8)
        for i in 0..<50 {
            let t = iso.string(from: rollNow.addingTimeInterval(Double(-60 * (i + 1))))
            let body = """
            {"type":"session_meta","payload":{"id":"mix-codex-\(i)","cwd":"/tmp/codex-proj-\(i)"}}
            {"type":"turn_context","payload":{"model":"gpt-6.3-astra"}}
            {"type":"event_msg","timestamp":"\(t)","payload":{"type":"token_count","info":{"total_token_usage":{"total_tokens":110},"last_token_usage":{"input_tokens":100,"output_tokens":10,"total_tokens":110,"cached_input_tokens":0}}}}
            """
            try body.write(to: mixCodexDir.appendingPathComponent("s-\(i).jsonl"), atomically: true, encoding: .utf8)
        }
        let (mixSnap, _) = NativeScan.collect(
            now: rollNow, directory: stateDir, manual: [],
            individualSources: [.claude, .codex],
            accessSource: { src, read in try read(src == .claude ? mixClaudeDir : mixCodexDir) }
        )
        let mixAll = mixSnap?.sessions ?? []
        precondition(mixAll.count == 51)
        let mixClaudeOnly = mixAll.filtered(.claude, sortedBy: .recent, limit: 50)
        precondition(mixClaudeOnly.count == 1 && mixClaudeOnly.first?.projectName == "older-claude")
        let mixCodexOnly = mixAll.filtered(.codex, sortedBy: .recent, limit: 50)
        precondition(mixCodexOnly.count == 50)

        // Deterministic model selection when two distinct messages share the exact same timestamp
        let tieStamp = "2026-12-01T15:00:00Z"
        for order in [["claude-opus-5-5", "claude-sonnet-5-5"], ["claude-sonnet-5-5", "claude-opus-5-5"]] {
            let tieDir = dir.appendingPathComponent("tie-\(order[0])/projects", isDirectory: true)
            let tieSub = tieDir.appendingPathComponent("tie-proj", isDirectory: true)
            try fm.createDirectory(at: tieSub, withIntermediateDirectories: true)
            let lines = [
                claudeEvent(id: "tie-m1-\(order[0])", session: "tie-sess", cwd: "/tmp/tie-app", input: 100, model: order[0], stamp: tieStamp),
                claudeEvent(id: "tie-m2-\(order[1])", session: "tie-sess", cwd: "/tmp/tie-app", input: 100, model: order[1], stamp: tieStamp),
            ]
            try lines.joined(separator: "\n").write(to: tieSub.appendingPathComponent("t.jsonl"), atomically: true, encoding: .utf8)
            let (tieSnap, _) = NativeScan.collect(
                now: rollNow, directory: stateDir, manual: [],
                individualSources: [.claude],
                accessSource: { _, read in try read(tieDir) }
            )
            precondition(tieSnap?.sessions?.first?.model == "Opus 5.5")
        }

        // --- ThemeMode persistence, ShadcnTheme tokens & ServiceBrand mapping checks ---
        let themeSuiteName = "beta.theme." + UUID().uuidString
        let themeSuite = UserDefaults(suiteName: themeSuiteName)!
        defer { themeSuite.removePersistentDomain(forName: themeSuiteName) }
        precondition(ThemeMode.read(from: themeSuite) == .system)
        ThemeMode.dark.save(to: themeSuite)
        precondition(ThemeMode.read(from: themeSuite) == .dark)
        precondition(ThemeMode.dark.colorScheme == .dark && ThemeMode.dark.nsAppearance?.name == .darkAqua)
        ThemeMode.light.save(to: themeSuite)
        precondition(ThemeMode.read(from: themeSuite) == .light)
        precondition(ThemeMode.light.colorScheme == .light && ThemeMode.light.nsAppearance?.name == .aqua)
        ThemeMode.system.save(to: themeSuite)
        precondition(ThemeMode.read(from: themeSuite) == .system && ThemeMode.system.colorScheme == nil && ThemeMode.system.nsAppearance == nil)
        themeSuite.set("corrupted", forKey: ThemeMode.storageKey)
        precondition(ThemeMode.read(from: themeSuite) == .system)

        let lightTheme = ShadcnTheme(isDark: false)
        let darkTheme = ShadcnTheme(isDark: true)
        precondition(lightTheme.backgroundHex == 0xFFFFFF && lightTheme.foregroundHex == 0x09090B && lightTheme.borderHex == 0xE4E4E7 && lightTheme.primaryHex == 0x18181B && lightTheme.mutedHex != lightTheme.borderHex)
        precondition(darkTheme.backgroundHex == 0x09090B && darkTheme.cardHex == 0x111113 && darkTheme.mutedHex == 0x18181B && darkTheme.secondaryHex == 0x18181B && darkTheme.foregroundHex == 0xFAFAFA && darkTheme.borderHex == 0x27272A && darkTheme.primaryHex == 0xFAFAFA && darkTheme.mutedHex != darkTheme.borderHex && darkTheme.secondaryHex != darkTheme.borderHex)
        precondition(ServiceBrand.forService("Claude") == .claude && ServiceBrand.forService("Gemini") == .gemini && ServiceBrand.forService("Codex") == .codex)
        precondition(ServiceBrand.claude.hex(dark: false) == 0xD97757 && ServiceBrand.claude.hex(dark: true) == 0xE08667)
        precondition(ServiceBrand.codex.hex(dark: false) == 0x10A37F && ServiceBrand.codex.hex(dark: true) == 0x19C37D)
        precondition(ServiceBrand.gemini.hex(dark: false) == 0x4285F4 && ServiceBrand.gemini.hex(dark: true) == 0x60A5FA)
        precondition(ServiceBrand.isCriticalQuota(left: 0) && ServiceBrand.isCriticalQuota(left: 10) && !ServiceBrand.isCriticalQuota(left: 10.1) && !ServiceBrand.isCriticalQuota(left: nil))
        precondition(SessionFilter.availableCases == [.all, .claude, .codex])
        let gemRec = SessionRecord(id: "gemini:test", provider: .gemini, projectName: "gem-app", model: "Gemini 2.5 Pro", tokens: 1200, cost: 0.15, calls: 2, lastActiveAt: 1000)
        precondition([gemRec].filtered(.gemini, sortedBy: .recent).count == 1 && [gemRec].filtered(.claude, sortedBy: .recent).isEmpty)
        let betaSnap = Snapshot(
            local: Money(at: 1000, day: nil, month: nil),
            codex: [Row(at: 1000, short: Limit(left: 50, reset: 2000), week: nil, service: "Codex", slot: 0, generation: "b0", code: "B1C2D3")],
            rows: [Row(at: 1000, short: Limit(left: 80, reset: 2000), week: nil, service: "Claude", generation: "c0", code: "C1D2E3")]
        )
        precondition(betaSnap.accountRows.count == 1 && betaSnap.service(at: 0) == "Codex")

        // --- BurnForecast compatibility checks in Beta target ---
        let bfNow = Date(timeIntervalSince1970: 1_766_350_000)
        let bfReset = bfNow.addingTimeInterval(10_800) // 3h left of 5h -> ideal 60%
        let bfLive = BurnForecast.compute(
            remainingPct: 40, resetAt: bfReset, windowSeconds: 18_000,
            measuredAt: bfNow, now: bfNow,
            displayState: .measured(Limit(left: 40, reset: bfReset.timeIntervalSince1970)),
            history: [QuotaSample(at: bfNow.timeIntervalSince1970 - 1800, rem: 55), QuotaSample(at: bfNow.timeIntervalSince1970, rem: 40)]
        )!
        precondition(bfLive.source == .live && bfLive.status == .danger && abs((bfLive.idealRemainingPct ?? 0) - 60.0) < 0.01)
        let bfFallback = BurnForecast.compute(
            remainingPct: 70, resetAt: bfReset, windowSeconds: 18_000,
            measuredAt: bfNow, now: bfNow,
            displayState: .measured(Limit(left: 70, reset: bfReset.timeIntervalSince1970)),
            history: []
        )!
        precondition(bfFallback.source == .windowAverage && bfFallback.status == .comfortable)
        precondition(BurnForecast.compute(remainingPct: 70, resetAt: bfReset, windowSeconds: 18_000, measuredAt: bfNow, now: bfNow, displayState: .stale, history: []) == nil)
        let bfExhausted = BurnForecast.compute(
            limit: Limit(left: 0, reset: bfReset.timeIntervalSince1970),
            window: .fiveHour, measuredAt: bfNow.timeIntervalSince1970 - 3600,
            now: bfNow.timeIntervalSince1970, history: nil
        )!
        precondition(bfExhausted.status == .exhausted)

        precondition(bfExhausted.status == .exhausted)

        // --- Beta AccountListLayout & Board.resolvedAccountListLayout checks ---
        let betaNowEpoch = bfNow.timeIntervalSince1970
        let betaClaudeSum = ServiceSummary(
            connected: true, at: betaNowEpoch, todayTokens: 2000, monthTokens: 20_000,
            todayCost: 0.5, monthCost: 5.0, todayCalls: 4, monthCalls: 40, recentModel: "Opus 5.5"
        )
        func makeBetaCodex(_ count: Int) -> [Row] {
            (0..<count).map { idx in
                Row(
                    at: betaNowEpoch,
                    short: Limit(left: 55, reset: betaNowEpoch + 3 * 3600),
                    week: Limit(left: 70, reset: betaNowEpoch + 4 * 86_400),
                    service: "Codex", slot: idx, generation: "beta-c-\(idx)",
                    code: String(format: "B%05d", idx),
                    shortHistory: [QuotaSample(at: betaNowEpoch - 1800, rem: 65), QuotaSample(at: betaNowEpoch, rem: 55)]
                )
            }
        }
        // Typical 2 Codex rows + Claude summary on 1080pt / 1440pt screen: expands fully without scroll
        let betaNormalSnap = Snapshot(
            local: Money(at: betaNowEpoch, day: 1.0, month: 10.0),
            codex: makeBetaCodex(2), rows: [], claude: betaClaudeSum
        )
        let betaNormalBoard = Board(
            snapshot: betaNormalSnap, now: betaNowEpoch,
            currency: Currency(rate: nil, requested: false),
            names: Names(), plansReady: true, availableScreenHeight: 1080
        )
        precondition(!betaNormalBoard.resolvedAccountListLayout().shouldScroll)
        precondition(!betaNormalBoard.resolvedAccountListLayout(expandedRowID: "beta-c-0").shouldScroll)

        // Many Codex rows + Claude summary + onboarding banner on 800pt screen: switches to safe scroll inside 800pt bounds
        let betaManySnap = Snapshot(
            local: Money(at: betaNowEpoch, day: 1.0, month: 10.0),
            codex: makeBetaCodex(12), rows: [], claude: betaClaudeSum
        )
        let betaSmallBoard = Board(
            snapshot: betaManySnap, now: betaNowEpoch,
            currency: Currency(rate: nil, requested: false),
            names: Names(), plansReady: true,
            availableScreenHeight: 800, hasOnboardingBanner: true
        )
        let betaSmallLayout = betaSmallBoard.resolvedAccountListLayout()
        let betaExpectedExtra = AccountListLayout.betaOnboardingBannerHeight
            + AccountListLayout.betaSummaryHeaderHeight
            + AccountListLayout.betaSummaryRowHeight
        precondition(betaSmallLayout.shouldScroll && betaSmallLayout.scrollViewportHeight == betaSmallLayout.maxListHeight)
        precondition(
            betaSmallLayout.maxListHeight + AccountListLayout.nonListChromeHeight + betaExpectedExtra
                <= 800 - AccountListLayout.popoverScreenMargin
        )

        // Manual-only profiles on 640pt screen + onboarding + Claude summary: safely scrolls within viewport floor
        let betaProfileDir = dir.appendingPathComponent("beta-layout-profiles", isDirectory: true)
        try fm.createDirectory(at: betaProfileDir, withIntermediateDirectories: true)
        var manyBetaPlans = PlanSettings()
        for _ in 0..<12 {
            try manyBetaPlans.addProfile("Claude", reserved: [], directory: betaProfileDir)
        }
        let betaProfilesOnlySnap = Snapshot(
            local: Money(at: betaNowEpoch, day: 1.0, month: 10.0),
            codex: [], rows: [], claude: betaClaudeSum
        )
        let betaProfilesSmallBoard = Board(
            snapshot: betaProfilesOnlySnap, now: betaNowEpoch,
            currency: Currency(rate: nil, requested: false),
            names: Names(), plans: manyBetaPlans, plansReady: true,
            availableScreenHeight: 640, hasOnboardingBanner: true
        )
        let betaProfilesLayout = betaProfilesSmallBoard.resolvedAccountListLayout()
        precondition(betaProfilesLayout.shouldScroll && betaProfilesLayout.maxListHeight == AccountListLayout.absoluteMinScrollHeight)

        print("Native fixture checks passed")
    }
}
