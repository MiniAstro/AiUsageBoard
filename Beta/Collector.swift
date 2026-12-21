import Foundation
import CryptoKit

private typealias Object = [String: Any]
private func integer(_ x: Any?) -> Int? {
    guard let n = x as? NSNumber, CFGetTypeID(n) != CFBooleanGetTypeID(),
          let i = Int(n.stringValue), i >= 0, i <= 10_000_000_000 else { return nil }
    return i
}
// A session can outgrow the per-call field limit. Reject non-integers and overflow.
private func sessionTotal(_ x: Any?) -> Int? {
    guard let n = x as? NSNumber, CFGetTypeID(n) != CFBooleanGetTypeID(),
          !CFNumberIsFloatType(n), let count = Int(n.stringValue), count > 0 else { return nil }
    return count
}
private func hashed(_ key: String) -> String {
    SHA256.hash(data: Data(key.utf8)).map { String(format: "%02x", $0) }.joined()
}

private func identity(_ value: Any?) -> String? {
    guard let raw = value as? String,
          !raw.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty else { return nil }
    return hashed(raw)
}

struct Metric {
    let at: Date
    let tokens: Int
    let cost: Double?
    let modelLabel: String?
    static func label(for model: String?, claude: Bool) -> String? {
        guard let raw = model?.lowercased() else { return nil }
        if !claude {
            if raw == "gpt-6.3-astra" { return "Astra 6.3" }
            if raw.hasPrefix("gpt-5") { return "GPT-5" }
            if raw.hasPrefix("gpt-") { return "GPT" }
            if raw.hasPrefix("o3") || raw.hasPrefix("o4") { return String(raw.prefix(2)).uppercased() }
            return nil
        }
        let known: [String: String] = [
            "claude-opus-5-5": "Opus 5.5",
            "claude-sonnet-5-5": "Sonnet 5.5",
            "claude-haiku-5-5": "Haiku 5.5",
            "claude-opus-5": "Opus 5",
            "claude-opus-4-8": "Opus 4.8",
            "claude-sonnet-4-6": "Sonnet 4.6",
            "claude-opus-4-5": "Opus 4.5",
            "claude-sonnet-4-5": "Sonnet 4.5",
            "claude-haiku-4-5": "Haiku 4.5",
            "claude-opus-4-1": "Opus 4.1",
            "claude-sonnet-4": "Sonnet 4",
            "claude-opus-4": "Opus 4",
        ]
        if let exact = known[raw] { return exact }
        if raw.contains("opus") { return "Opus" }
        if raw.contains("sonnet") { return "Sonnet" }
        if raw.contains("haiku") { return "Haiku" }
        return nil
    }
    init?(_ at: Date, _ model: String?, _ counts: [String: Any], claude: Bool) {
        guard let input = integer(counts["input_tokens"]), let output = integer(counts["output_tokens"]) else { return nil }
        self.at = at
        self.modelLabel = Self.label(for: model, claude: claude)
        let i = Double(input), o = Double(output)
        if !claude {
            tokens = input + output
            guard tokens > 0, tokens == integer(counts["total_tokens"]) else { return nil }
            guard model == "gpt-6.3-astra", let hits = integer(counts["cached_input_tokens"]), hits <= input,
                  integer(counts["cache_write_input_tokens"] ?? 0) == 0 else { cost = nil; return }
            let c = Double(hits)
            cost = (input <= 272000 ? (i-c)*8 + o*40 + c*0.4 : (i-c)*16 + o*60 + c*0.8)/1e6
            return
        }
        guard let hits = integer(counts["cache_read_input_tokens"]),
              let writes = integer(counts["cache_creation_input_tokens"]) else { return nil }
        tokens = input + output + hits + writes
        let rates: (Double, Double, Double)
        switch model {
        case "claude-opus-5-5": rates = (4,20,0.2)
        case "claude-sonnet-5-5": rates = (2,10,0.1)
        case "claude-opus-5", "claude-opus-4-8": rates = (5,25,0.5)
        case "claude-sonnet-4-6": rates = (3,15,0.3)
        case "claude-haiku-5-5": rates = tokens-output <= 100000 ? (0.1,0.5,0.01) : (0.5,2.5,0.05)
        default: cost = nil; return
        }
        var weighted = i
        if writes > 0 {
            guard let creation = counts["cache_creation"] as? Object,
                  let h = integer(creation["ephemeral_1h_input_tokens"]),
                  let m = integer(creation["ephemeral_5m_input_tokens"]), h+m == writes else { cost = nil; return }
            weighted += 2*Double(h) + 1.25*Double(m)
        }
        cost = (weighted*rates.0 + o*rates.1 + Double(hits)*rates.2)/1e6
    }
}

private struct Total: Hashable { let session: String; let count: Int }
// Date formatters can truncate fractions to milliseconds. Keep the exact fraction
// for ordering and copy identity, normalizing equivalent offsets and trailing zeros.
private struct Instant: Hashable, Comparable {
    let second: Date
    let nanos: Int
    init?(_ stamp: String, formatter: ISO8601DateFormatter) {
        var base = stamp
        if let dot = stamp.firstIndex(of: ".") {
            let digits = stamp[stamp.index(after: dot)...].prefix { $0.isASCII && $0.isNumber }
            guard (1...9).contains(digits.count),
                  let value = Int(String(digits) + String(repeating: "0", count: 9-digits.count)) else { return nil }
            nanos = value
            base.removeSubrange(dot..<digits.endIndex)
        } else { nanos = 0 }
        guard let date = formatter.date(from: base) else { return nil }
        second = date
    }
    static func < (lhs: Self, rhs: Self) -> Bool {
        (lhs.second, lhs.nanos) < (rhs.second, rhs.nanos)
    }
    var date: Date {
        // Even the last nanosecond must stay on the correct side of local midnight.
        second.addingTimeInterval(Double(nanos / 1000) / 1e6)
    }
}
private struct CopyKey: Hashable { let time: Instant; let count: Int }
// Evidence is scan-local. Compare the precise instant and complete token_count
// payload (except its source); never infer relay status from time and total alone.
private struct RelayKey: Hashable {
    let time: Instant
    let body: SHA256.Digest
    init?(_ payload: Object, time: Instant) {
        let last = (payload["info"] as? Object)?["last_token_usage"] as? Object
        let limits = payload["rate_limits"] as? Object
        guard (last?["input_tokens"] != nil && last?["output_tokens"] != nil)
                || limits?["primary"] is Object || limits?["secondary"] is Object else { return nil }
        var fields = payload
        fields.removeValue(forKey:"usage_source")
        guard let bytes = try? JSONSerialization.data(withJSONObject:fields, options:.sortedKeys) else { return nil }
        self.time = time
        self.body = SHA256.hash(data:bytes)
    }
}
private struct RouteEvidence {
    let exact: RelayKey?
    let total: Total?
    let account: String
    let time: Instant
}
private struct Reading {
    let time: Instant
    let account: String
    let row: Row
    let proof: RouteEvidence?
}
private struct Observation {
    let total: Total
    let relay: Bool
    let proof: RouteEvidence?
    let identified: Bool
    let time: Instant
    let metric: Metric?
    let input: Int?
}

enum SessionSanitizer {
    private static let leadingContainers: Set<String> = [
        "workspaces", "workspace", "projects", "project", "repos", "repo",
        "src", "dev", "code", "work", "desktop", "documents", "downloads",
        "orca", "bots", "github", "gitlab", "git", "home", "users", "private", "var", "tmp",
    ]

    static func currentUsername() -> String {
        RealHome.directory().lastPathComponent.lowercased()
    }

    static func fallbackLabel(sessionHash: String) -> String {
        "세션 " + String(sessionHash.prefix(8))
    }

    private static func normalizedTokens(_ text: String) -> [String] {
        text.lowercased().split { $0 == "-" || $0 == "_" || $0 == "." || $0 == " " }.map(String.init)
    }

    private static func containsTokenSequence(_ haystack: [String], _ needle: [String]) -> Bool {
        guard !needle.isEmpty, needle.count <= haystack.count else { return false }
        for start in 0...(haystack.count - needle.count) {
            if Array(haystack[start..<(start + needle.count)]) == needle {
                return true
            }
        }
        return false
    }

    static func sanitizeCandidate(_ raw: String, blockedUsers: Set<String>) -> String? {
        let trimmed = raw.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty, trimmed != "/", trimmed != ".", trimmed != "..",
              !trimmed.hasPrefix("."), !trimmed.hasPrefix("-"),
              !trimmed.contains("/"), !trimmed.contains("\\"),
              !trimmed.contains("@") else { return nil }
        let lower = trimmed.lowercased()
        let candTokens = normalizedTokens(lower)
        guard !candTokens.isEmpty, lower != "users", lower != "home" else { return nil }
        for user in blockedUsers {
            let uLower = user.lowercased()
            guard !uLower.isEmpty else { continue }
            if lower == uLower { return nil }
            let uTokens = normalizedTokens(uLower)
            if containsTokenSequence(candTokens, uTokens) { return nil }
        }
        return trimmed.count > 40 ? String(trimmed.prefix(40)) : trimmed
    }

    static func fromCWD(_ cwd: String?, currentUser: String = currentUsername()) -> String? {
        guard let raw = cwd?.trimmingCharacters(in: .whitespacesAndNewlines),
              raw.hasPrefix("/") else { return nil }
        let url = URL(fileURLWithPath: raw).standardizedFileURL
        let comps = url.pathComponents
        guard comps.count >= 2 else { return nil }
        var blocked = Set([currentUser.lowercased()].filter { !$0.isEmpty })
        for idx in comps.indices {
            let seg = comps[idx].lowercased()
            if seg == "users" || seg == "home" {
                if idx + 1 < comps.count {
                    blocked.insert(comps[idx + 1].lowercased())
                }
                if comps.count <= idx + 2 {
                    return nil
                }
            }
        }
        guard let last = comps.last else { return nil }
        return sanitizeCandidate(last, blockedUsers: blocked)
    }

    static func fromClaudeDir(_ dirName: String?, currentUser: String = currentUsername()) -> String? {
        guard let raw = dirName?.trimmingCharacters(in: .whitespacesAndNewlines), !raw.isEmpty else { return nil }
        let userLower = currentUser.lowercased()
        let normUser = userLower.replacingOccurrences(of: ".", with: "-")
        var blocked = Set([userLower, normUser].filter { !$0.isEmpty })
        let lowerRaw = raw.lowercased()

        // Find "-users-" or "-home-" anywhere in a path-encoded directory name
        // (including APFS prefixes like "-System-Volumes-Data-Users-...").
        let usersRange = lowerRaw.range(of: "-users-", options: .backwards)
        let homeRange = lowerRaw.range(of: "-home-", options: .backwards)
        let markerRange: Range<String.Index>? = {
            switch (usersRange, homeRange) {
            case let (u?, h?): return u.lowerBound > h.lowerBound ? u : h
            case let (u?, nil): return u
            case let (nil, h?): return h
            case (nil, nil): return nil
            }
        }()

        if let markerRange {
            let afterMarker = String(raw[markerRange.upperBound...])
            guard !afterMarker.isEmpty else { return nil }
            let afterLower = afterMarker.lowercased()
            let rest: String
            if !normUser.isEmpty && afterLower == normUser {
                return nil
            } else if !normUser.isEmpty && afterLower.hasPrefix(normUser + "-") {
                rest = String(afterMarker.dropFirst(normUser.count + 1))
            } else {
                guard let dashIdx = afterMarker.firstIndex(of: "-") else { return nil }
                let extractedUser = String(afterMarker[..<dashIdx]).lowercased()
                if !extractedUser.isEmpty { blocked.insert(extractedUser) }
                rest = String(afterMarker[afterMarker.index(after: dashIdx)...])
            }
            guard !rest.isEmpty else { return nil }
            if rest.hasPrefix("-") {
                // Hidden folder under home (e.g. "-Users-alice--ssh", "-Users-alice--claude"):
                // only allow descending when a known container folder has a child project segment.
                var stripped = rest
                while stripped.hasPrefix("-") { stripped.removeFirst() }
                var tokens = stripped.split(separator: "-", omittingEmptySubsequences: true).map(String.init)
                guard tokens.count > 1, leadingContainers.contains(tokens[0].lowercased()) else {
                    return nil
                }
                while tokens.count > 1, leadingContainers.contains(tokens[0].lowercased()) {
                    tokens.removeFirst()
                }
                return sanitizeCandidate(tokens.joined(separator: "-"), blockedUsers: blocked)
            }
            var tokens = rest.split(separator: "-", omittingEmptySubsequences: true).map(String.init)
            while tokens.count > 1, leadingContainers.contains(tokens[0].lowercased()) {
                tokens.removeFirst()
            }
            return sanitizeCandidate(tokens.joined(separator: "-"), blockedUsers: blocked)
        }
        // Never return raw "-"-prefixed encoded path strings (e.g. "-Users", "-tmp-foo").
        if raw.hasPrefix("-") { return nil }
        return sanitizeCandidate(raw, blockedUsers: blocked)
    }

    static func projectName(
        cwd: String?,
        dirName: String?,
        sessionHash: String,
        currentUser: String = currentUsername()
    ) -> String {
        if let fromPath = fromCWD(cwd, currentUser: currentUser) {
            return fromPath
        }
        if let fromDir = fromClaudeDir(dirName, currentUser: currentUser) {
            return fromDir
        }
        return fallbackLabel(sessionHash: sessionHash)
    }
}

private struct ClaudeRecord {
    let metric: Metric
    let session: String
}

final class NativeScan {
    let now: Date
    let calendar = Calendar(identifier: .gregorian)
    private let whole = ISO8601DateFormatter()
    private var messages = [String:ClaudeRecord]()
    private var claudeSessionNames = [String:String]()
    private var codexSessionNames = [String:String]()
    private var observations = [Observation]()
    private var baseline = [String:Int]()
    private var readings = [Reading]()
    private var relays = Set<RelayKey>()
    private var replayTimes = [Total:[String:Instant]]()
    private func copied(_ evidence: RouteEvidence?) -> Bool {
        guard let evidence else { return false }
        if let exact = evidence.exact, relays.contains(exact) { return true }
        // A changed body alone cannot make a known relay total a new call.
        guard let key = evidence.total, let times = replayTimes[key] else { return false }
        return times.contains { owner, first in
            first <= evidence.time && (owner.isEmpty || evidence.account.isEmpty || owner == evidence.account)
        }
    }
    private var parent = [Total:Total]()
    private var copies = [CopyKey:Total]()
    private var claudeConnected = false
    private var codexConnected = false
    private(set) var incomplete = false
    private var day: Date { calendar.startOfDay(for: now) }
    private lazy var start = calendar.date(byAdding: .day, value: -83, to: day)!
    private lazy var month = calendar.dateInterval(of: .month, for: now)!.start
    init(now: Date = Date()) {
        self.now = now
    }

    private func root(_ key: Total) -> Total {
        var node = key
        while let next = parent[node] { node = next }
        if node != key { parent[key] = node }
        return node
    }
    private func ingest(
        _ data: Data,
        claude: Bool,
        session: inout String?,
        model: inout String?,
        projectDir: String? = nil,
        fallbackSession: String? = nil
    ) {
        guard let event = (try? JSONSerialization.jsonObject(with: data)) as? Object,
              let type = event["type"] as? String else { return }
        let p = event["payload"] as? Object ?? [:]
        if !claude && type == "session_meta" {
            session = identity(p["id"])
            model = nil
            if let session, let safeName = SessionSanitizer.fromCWD(p["cwd"] as? String) {
                codexSessionNames[session] = safeName
            }
        }
        if !claude && type == "turn_context" { model = p["model"] as? String }
        guard let stamp = event["timestamp"] as? String,
              let instant = Instant(stamp, formatter: whole), instant.date <= now else { return }
        let t = instant.date
        if claude {
            guard t >= start, type == "assistant", let m = event["message"] as? Object,
                  let id = m["id"] as? String, !id.isEmpty, let u = m["usage"] as? Object,
                  let metric = Metric(t, m["model"] as? String, u, claude: true) else { return }
            let rawSession = (event["sessionId"] as? String)?.trimmingCharacters(in: .whitespacesAndNewlines)
            let sessionKey: String
            if let rawSession, !rawSession.isEmpty {
                sessionKey = hashed(rawSession)
            } else if let fallbackSession, !fallbackSession.isEmpty {
                sessionKey = hashed("file:" + fallbackSession)
            } else if let projectDir, !projectDir.isEmpty {
                sessionKey = hashed("dir:" + projectDir)
            } else {
                sessionKey = hashed("claude-default")
            }
            if let cwdName = SessionSanitizer.fromCWD(event["cwd"] as? String) {
                claudeSessionNames[sessionKey] = cwdName
            } else if claudeSessionNames[sessionKey] == nil,
                      let dirName = SessionSanitizer.fromClaudeDir(projectDir) {
                claudeSessionNames[sessionKey] = dirName
            }
            let k = hashed(id)
            if messages[k]?.metric.at ?? .distantPast <= t {
                messages[k] = ClaudeRecord(metric: metric, session: sessionKey)
            }
            return
        }
        guard p["type"] as? String == "token_count" else { return }
        let source = (p["usage_source"] as? String)?.trimmingCharacters(in:.whitespacesAndNewlines).lowercased()
        let relay = source == "teamai"
        let exact = t >= start && (relay || source == nil || source == "") ? RelayKey(p,time:instant) : nil
        if relay, let exact { relays.insert(exact) }
        guard let session else { return }
        let limits = p["rate_limits"] as? Object
        let account: String
        if let raw = limits?["account_id"] as? String,
           raw == raw.trimmingCharacters(in: .whitespacesAndNewlines),
           p["account_id"] == nil || p["account_id"] as? String == raw,
           let id = identity(raw) {
            account = id
        } else { account = "" }
        let identified = source == "direct" || !account.isEmpty
        let info = p["info"] as? Object ?? [:]
        let totals = info["total_token_usage"] as? Object
        let total = sessionTotal(totals?["total_tokens"]).map { Total(session:session,count:$0) }
        let proof = source == "direct" ? nil : RouteEvidence(exact:exact,total:total,account:account,time:instant)
        if !relay, t >= min(month, now.addingTimeInterval(-7*86400)),
           let limits, limits["limit_id"] as? String == "codex" {
            var short: Limit?, week: Limit?
            for window in ["primary","secondary"] {
                guard let w = limits[window] as? Object, let used = w["used_percent"] as? NSNumber,
                      CFGetTypeID(used) != CFBooleanGetTypeID(), (0...100).contains(used.doubleValue) else { continue }
                let limit = Limit(left: 100-used.doubleValue, reset: integer(w["resets_at"]).map(Double.init))
                if integer(w["window_minutes"]) == 300 { short = limit }
                if integer(w["window_minutes"]) == 10080 { week = limit }
            }
            let row = Row(at: t.timeIntervalSince1970, short: short, week: week)
            readings.append(Reading(time:instant,account:account,row:row,proof:proof))
        }
        guard let key = total else { return }
        if relay {
            let first = replayTimes[key]?[account] ?? instant
            replayTimes[key, default: [:]][account] = min(first, instant)
        }
        if t < start { baseline[session] = max(key.count, baseline[session] ?? 0); return }
        let u = info["last_token_usage"] as? Object ?? [:]
        let metric = info["last_usage_includes_reasoning"] as? Bool == false ? nil : Metric(t, model, u, claude: false)
        observations.append(Observation(total:key, relay:relay, proof:proof, identified:identified,
                                        time:instant, metric:metric, input:integer(u["input_tokens"])))
    }

    func readLog(_ url: URL, claude: Bool, projectDir: String? = nil, fallbackSession: String? = nil) throws {
        let file = try FileHandle(forReadingFrom: url)
        defer { try? file.close() }
        var session: String?, model: String?
        var line = Data(), skip = false
        let fileStem = fallbackSession ?? url.deletingPathExtension().lastPathComponent
        func consume() {
            defer { line.removeAll(keepingCapacity: true); skip = false }
            if skip || line.isEmpty { return }
            if claude {
                guard line.range(of: Data("\"usage\"".utf8)) != nil else { return }
            } else {
                let prefix = line.prefix(512)
                guard ["session_meta","turn_context","token_count"].contains(where: { prefix.range(of: Data($0.utf8)) != nil }) else { return }
            }
            autoreleasepool {
                ingest(line, claude: claude, session: &session, model: &model,
                       projectDir: projectDir, fallbackSession: fileStem)
            }
        }
        while let chunk = try file.read(upToCount: 65536), !chunk.isEmpty {
            var part = chunk[...]
            while !part.isEmpty {
                let end = part.firstIndex(of: 10) ?? part.endIndex
                if !skip { line.append(part[..<end]) }
                if line.count > 8*1024*1024 { skip = true; incomplete = true }
                if end == part.endIndex { break }
                consume()
                part = part[(end+1)...]
            }
        }
        consume()
    }

    private func folder(_ url: URL, claude: Bool) throws {
        var isDir: ObjCBool = false
        guard FileManager.default.fileExists(atPath: url.path, isDirectory: &isDir),
              isDir.boolValue, FileManager.default.isReadableFile(atPath: url.path) else {
            throw CocoaError(.fileReadNoPermission)
        }
        let rootComps = url.standardizedFileURL.pathComponents
        let keys: Set<URLResourceKey> = [.isRegularFileKey,.isSymbolicLinkKey,.contentModificationDateKey]
        guard let files = FileManager.default.enumerator(at: url, includingPropertiesForKeys: Array(keys),
            options: [.skipsHiddenFiles,.skipsPackageDescendants], errorHandler: { _,_ in self.incomplete = true; return true })
        else { throw CocoaError(.fileReadNoPermission) }
        for case let file as URL in files {
            do {
                let info = try file.resourceValues(forKeys: keys)
                if info.isSymbolicLink == true { continue }
                guard file.pathExtension == "jsonl", info.isRegularFile == true else { continue }
                if claude && (info.contentModificationDate ?? now) < start { continue }
                let projectDir: String?
                if claude {
                    let comps = file.standardizedFileURL.pathComponents
                    projectDir = comps.count > rootComps.count + 1 ? comps[rootComps.count] : nil
                } else {
                    projectDir = nil
                }
                try readLog(file, claude: claude, projectDir: projectDir)
            } catch { incomplete = true }
        }
    }

    private func latestQuotas() -> [String:Row] {
        var accounts = [String:Row](), times = [String:Instant]()
        for reading in readings {
            if copied(reading.proof) { continue }
            let key = reading.account
            if let time = times[key], time > reading.time { continue }
            let row = reading.row
            if times[key] == reading.time, let prior = accounts[key] {
                accounts[key] = Row(at:row.at, short:prior.short == row.short ? row.short : nil,
                                    week:prior.week == row.week ? row.week : nil)
            } else {
                times[key] = reading.time
                accounts[key] = row
            }
        }
        return accounts
    }

    private struct Aggregate {
        let money: Money
        let claude: ServiceSummary
        let codex: ServiceSummary
        let sessions: [SessionRecord]
    }

    private struct SessionAccumulator {
        var tokens = 0
        var cost: Double? = nil
        var calls = 0
        var lastActiveAt: Date = .distantPast
        var modelCounts = [String: Int]()
        var latestModelAt: Date = .distantPast
        var latestModel: String? = nil

        mutating func add(at: Date, tokens: Int, cost: Double?, model: String?) {
            self.tokens += tokens
            self.calls += 1
            if let cost { self.cost = (self.cost ?? 0) + cost }
            if at > self.lastActiveAt { self.lastActiveAt = at }
            if let model {
                modelCounts[model, default: 0] += 1
                if at > latestModelAt || (at == latestModelAt && (latestModel == nil || model < latestModel!)) {
                    latestModelAt = at
                    latestModel = model
                }
            }
        }

        var primaryModel: String? {
            guard !modelCounts.isEmpty else { return latestModel }
            return modelCounts.max { lhs, rhs in
                if lhs.value != rhs.value { return lhs.value < rhs.value }
                if lhs.key == latestModel { return false }
                if rhs.key == latestModel { return true }
                return lhs.key > rhs.key
            }?.key ?? latestModel
        }
    }

    private func aggregate() -> Aggregate {
        var high = baseline, deltas = [Total:Int](), groups = [Total:[Observation]]()
        func priority(_ event: Observation) -> Int {
            if event.relay || copied(event.proof) { return 1 }
            return event.identified ? 0 : 2
        }
        let ordered = observations.sorted {
            if $0.time != $1.time { return $0.time < $1.time }
            if $0.total.count != $1.total.count { return $0.total.count < $1.total.count }
            return priority($0) < priority($1)
        }
        parent.removeAll()
        copies.removeAll()
        var accepted = [Observation]()
        for event in ordered {
            let k = event.total
            if priority(event) == 1 {
                high[k.session] = max(high[k.session] ?? 0, k.count)
                continue
            }
            let fingerprint = CopyKey(time:event.time,count:k.count)
            let a = root(k), b = root(copies[fingerprint] ?? k)
            if a != b { parent[a] = b }
            copies[fingerprint] = k
            if deltas[k] == nil {
                deltas[k] = k.count - (high[k.session] ?? 0)
                high[k.session] = max(high[k.session] ?? 0, k.count)
            }
            accepted.append(event)
        }
        for event in accepted { groups[root(event.total), default: []].append(event) }

        let fiveHoursAgo = now.addingTimeInterval(-5 * 3600)
        let thirtyDaysAgo = now.addingTimeInterval(-30 * 86400)
        var daily = [String:Int](), todayCost: Double?, monthCost: Double?
        var cTodayTok = 0, cMonthTok = 0, cTodayCalls = 0, cMonthCalls = 0
        var cFiveTok = 0, cFiveCalls = 0
        var cTodayCost: Double?, cMonthCost: Double?, cFiveCost: Double?, cRecentAt: Date?, cRecentModel: String?
        var oTodayTok = 0, oMonthTok = 0, oTodayCalls = 0, oMonthCalls = 0
        var oFiveTok = 0, oFiveCalls = 0
        var oTodayCost: Double?, oMonthCost: Double?, oFiveCost: Double?, oRecentAt: Date?, oRecentModel: String?
        var claudeSessions = [String: SessionAccumulator]()
        var codexSessions = [String: SessionAccumulator]()

        func addTotal(_ t: Date, _ tokens: Int, _ cost: Double?) {
            daily[ActivityGrid.key(t, calendar: calendar), default: 0] += tokens
            guard let cost else { return }
            if t >= month { monthCost = (monthCost ?? 0) + cost }
            if t >= day { todayCost = (todayCost ?? 0) + cost }
        }
        for record in messages.values {
            let m = record.metric
            addTotal(m.at, m.tokens, m.cost)
            if m.at >= fiveHoursAgo && m.at <= now {
                cFiveTok += m.tokens
                cFiveCalls += 1
                if let cost = m.cost { cFiveCost = (cFiveCost ?? 0) + cost }
            }
            if m.at >= month {
                cMonthTok += m.tokens
                cMonthCalls += 1
                if let cost = m.cost { cMonthCost = (cMonthCost ?? 0) + cost }
            }
            if m.at >= day {
                cTodayTok += m.tokens
                cTodayCalls += 1
                if let cost = m.cost { cTodayCost = (cTodayCost ?? 0) + cost }
            }
            if let label = m.modelLabel, cRecentAt == nil || m.at > cRecentAt! {
                cRecentAt = m.at
                cRecentModel = label
            }
            if m.at >= thirtyDaysAgo && m.at <= now {
                claudeSessions[record.session, default: SessionAccumulator()]
                    .add(at: m.at, tokens: m.tokens, cost: m.cost, model: m.modelLabel)
            }
        }
        for group in groups.values {
            let time = group[0].time
            guard let limit = group.compactMap({ deltas[$0.total] }).min(),
                  let m = group.first(where: { $0.time == time && $0.metric != nil })?.metric,
                  m.tokens <= limit, Set(group.compactMap { $0.metric?.tokens }).count == 1,
                  Set(group.compactMap { $0.metric == nil ? nil : $0.input }).count == 1 else { continue }
            let prices = Set(group.compactMap { $0.metric?.cost })
            let price = group.first(where: { $0.time == time && $0.metric?.cost != nil })?.metric?.cost
            let resolvedCost = prices.count == 1 ? price : nil
            let date = time.date
            addTotal(date, m.tokens, resolvedCost)
            if date >= fiveHoursAgo && date <= now {
                oFiveTok += m.tokens
                oFiveCalls += 1
                if let cost = resolvedCost { oFiveCost = (oFiveCost ?? 0) + cost }
            }
            if date >= month {
                oMonthTok += m.tokens
                oMonthCalls += 1
                if let cost = resolvedCost { oMonthCost = (oMonthCost ?? 0) + cost }
            }
            if date >= day {
                oTodayTok += m.tokens
                oTodayCalls += 1
                if let cost = resolvedCost { oTodayCost = (oTodayCost ?? 0) + cost }
            }
            if let label = m.modelLabel, oRecentAt == nil || date > oRecentAt! {
                oRecentAt = date
                oRecentModel = label
            }
            if date >= thirtyDaysAgo && date <= now {
                let sessionKey = group[0].total.session
                codexSessions[sessionKey, default: SessionAccumulator()]
                    .add(at: date, tokens: m.tokens, cost: resolvedCost, model: m.modelLabel)
            }
        }
        var sessionList = [SessionRecord]()
        for (key, acc) in claudeSessions {
            let name = claudeSessionNames[key] ?? SessionSanitizer.fallbackLabel(sessionHash: key)
            sessionList.append(SessionRecord(
                id: "claude:" + key,
                provider: .claude,
                projectName: name,
                model: acc.primaryModel,
                tokens: acc.tokens,
                cost: acc.cost,
                calls: acc.calls,
                lastActiveAt: acc.lastActiveAt.timeIntervalSince1970
            ))
        }
        for (key, acc) in codexSessions {
            let name = codexSessionNames[key] ?? SessionSanitizer.fallbackLabel(sessionHash: key)
            sessionList.append(SessionRecord(
                id: "codex:" + key,
                provider: .codex,
                projectName: name,
                model: acc.primaryModel,
                tokens: acc.tokens,
                cost: acc.cost,
                calls: acc.calls,
                lastActiveAt: acc.lastActiveAt.timeIntervalSince1970
            ))
        }
        let recentSessions = sessionList.filtered(.all, sortedBy: .recent)

        let stamp = now.timeIntervalSince1970
        let money = Money(at: stamp, day: todayCost, month: monthCost, daily: daily)
        let claudeSum = ServiceSummary(
            connected: claudeConnected, at: stamp,
            todayTokens: cTodayTok, monthTokens: cMonthTok,
            todayCost: cTodayCost, monthCost: cMonthCost,
            todayCalls: cTodayCalls, monthCalls: cMonthCalls,
            recentModel: cRecentModel,
            fiveHourTokens: cFiveTok, fiveHourCost: cFiveCost, fiveHourCalls: cFiveCalls
        )
        let codexSum = ServiceSummary(
            connected: codexConnected, at: stamp,
            todayTokens: oTodayTok, monthTokens: oMonthTok,
            todayCost: oTodayCost, monthCost: oMonthCost,
            todayCalls: oTodayCalls, monthCalls: oMonthCalls,
            recentModel: oRecentModel,
            fiveHourTokens: oFiveTok, fiveHourCost: oFiveCost, fiveHourCalls: oFiveCalls
        )
        return Aggregate(money: money, claude: claudeSum, codex: codexSum, sessions: recentSessions)
    }

    func money() -> Money {
        aggregate().money
    }

    private struct Binding: Codable {
        let code: String
        let generation: String
    }
    func snapshot(directory: URL, manual: [String]) throws -> Snapshot {
        let file = directory.appendingPathComponent("beta-codes.json")
        var map = FileManager.default.fileExists(atPath: file.path)
            ? try JSONDecoder().decode([String:Binding].self, from: Data(contentsOf: file)) : [:]
        guard Set(map.values.map(\.generation)).count == map.count,
              Set(map.values.map(\.code)).count == map.count,
              map.values.allSatisfy({ UUID(uuidString: $0.generation) != nil &&
                  $0.code.range(of: "^[A-Z0-9]{6}$", options: .regularExpression) != nil })
        else { throw CocoaError(.fileReadCorruptFile) }
        var used = Set(map.values.map(\.code)).union(manual)
        func bind(_ key: String, _ original: Row) -> Row {
            var row = original
            let old = map[key]
            if old == nil || manual.contains(old!.code) {
                var code: String
                repeat {
                    code = String((0..<6).map { _ in "ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789".randomElement()! })
                } while used.contains(code) || !code.contains(where: \.isNumber) || !code.contains(where: \.isLetter)
                used.insert(code)
                map[key] = Binding(code: code, generation: old?.generation ?? UUID().uuidString)
            }
            row.code = map[key]?.code
            row.generation = map[key]?.generation
            return row
        }
        let accounts = latestQuotas()
        var local = accounts.keys.filter { !$0.isEmpty }.sorted().map { bind("codex-"+$0, accounts[$0]!) }
        if var unknown = accounts[""] {
            unknown.accountUnverified = true
            local.append(unknown)
        }
        if !map.isEmpty { try JSONEncoder().encode(map).write(to: file, options: .atomic) }
        let totals = aggregate()
        return Snapshot(
            local: totals.money,
            codex: local,
            rows: [],
            claude: claudeConnected ? totals.claude : nil,
            codexSummary: codexConnected ? totals.codex : nil,
            sessions: totals.sessions
        )
    }

    static func collect(
        now: Date = Date(),
        directory: URL?,
        manual: [String],
        individualSources: [Source],
        accessSource: (Source, (URL) throws -> Void) throws -> Void
    ) -> (Snapshot?, String) {
        guard !individualSources.isEmpty else {
            return (nil, "Claude Code 또는 Codex 폴더를 연결하세요")
        }
        let scan = NativeScan(now: now)
        var missing = [String]()
        var connectedCount = 0

        for source in individualSources {
            do {
                try accessSource(source) { url in
                    try scan.folder(url, claude: source == .claude)
                    if source == .claude {
                        scan.claudeConnected = true
                    } else {
                        scan.codexConnected = true
                    }
                    connectedCount += 1
                }
            } catch { missing.append(source.title) }
        }

        if connectedCount == 0 && !missing.isEmpty {
            return (nil, "재선택 필요 · " + missing.joined(separator: ", "))
        }

        guard let dir = directory, let result = try? scan.snapshot(directory: dir, manual: manual) else {
            return (nil, "로컬 설정 저장 실패")
        }
        let status: String
        if !missing.isEmpty {
            status = "재선택 필요 · " + missing.joined(separator: ", ")
        } else if scan.incomplete {
            status = "일부 기록 읽기 실패"
        } else {
            status = "10분마다 갱신"
        }
        return (result, status)
    }

    static func collect(manual: [String]) -> (Snapshot?, String) {
        collect(
            directory: Currency.directory,
            manual: manual,
            individualSources: Source.allCases.filter(\.selected),
            accessSource: { source, read in try source.access(read) }
        )
    }
}
