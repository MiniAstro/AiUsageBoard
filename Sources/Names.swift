import Foundation

struct Names: Codable {
    static let previous = ["A", "B", "C", "D", "E", "개인"]
    static let stars = ["Vega", "Rigel", "Sirius", "Altair", "Spica", "Arcturus"]
    var version: Int? = 3
    var labels = Array(repeating: "", count: 6)
    var bindings: [String]? = Array(repeating: "", count: 6)
    var custom: [String: String]? = nil

    var allCustomLabels: [String] {
        labels.filter { !$0.isEmpty } + (custom?.values.filter { !$0.isEmpty } ?? [])
    }

    static func read(_ directory: URL? = Currency.directory) -> Self {
        guard let file = directory?.appendingPathComponent("names.json"),
              let data = try? Data(contentsOf: file),
              var names = try? JSONDecoder().decode(Names.self, from: data),
              names.labels.count == 6, names.labels.allSatisfy({ $0.isEmpty || valid($0) }),
              (names.custom?.values.allSatisfy({ $0.isEmpty || valid($0) }) ?? true)
        else { return Self() }
        if names.version != 3 {
            for i in previous.indices where names.labels[i] == (names.version == nil ? previous[i] : stars[i]) {
                names.labels[i] = ""
            }
            names.bindings = Array(repeating: "", count: 6)
            names.version = 3
        }
        guard names.bindings?.count == 6 else { return Self() }
        return names
    }
    mutating func bind(_ rows: [Row?]) {
        for i in labels.indices where !labels[i].isEmpty && bindings?[i] == "" {
            if rows.indices.contains(i),
               let row = rows[i],
               row.fixedSlot == nil || row.fixedSlot == i,
               row.service == nil || row.service == "Claude",
               let key = row.generation {
                bindings?[i] = key
            }
        }
    }
    private struct Reservation: Decodable { let code: String }
    static func reserved(_ label: String, registry: URL?) -> Bool {
        guard let registry, let data = try? Data(contentsOf: registry),
              let entries = try? JSONDecoder().decode([String:Reservation].self, from: data) else { return true }
        return entries.values.contains { $0.code == label }
    }
    static func valid(_ label: String) -> Bool {
        label.range(of: "^[가-힣A-Za-z0-9]{1,8}$", options: .regularExpression) != nil
    }
    func save(_ directory: URL? = Currency.directory) throws {
        let active = allCustomLabels
        guard let file = directory?.appendingPathComponent("names.json"),
              active.allSatisfy(Self.valid), Set(active).count == active.count else { throw CocoaError(.fileWriteUnknown) }
        try JSONEncoder().encode(self).write(to: file, options: .atomic)
    }
    func title(_ i: Int, row: Row?) -> String {
        guard let row, let generation = row.generation, let code = row.code else { return "—" }
        let fixed = row.fixedSlot ?? (row.service == nil && i < 6 ? i : nil)
        if let fixed, fixed < 6, bindings?[fixed] == generation, !labels[fixed].isEmpty { return labels[fixed] }
        if let alias = custom?[generation], !alias.isEmpty { return alias }
        return code
    }
}

struct DisplayGate {
    private(set) var ready = false
    private(set) var request: UUID?
    mutating func refresh() { request = nil; ready = false }
    mutating func finish(success: Bool) { request = nil; ready = success }
    mutating func clear() { request = nil }
    mutating func begin() -> UUID? {
        guard ready else { return nil }
        request = UUID()
        return request
    }
}

struct AccountEdit {
    var generation: String?
    var alias = ""
    var draft = ""
    var revealed = ""
    mutating func reset(_ key: String?, label: String) {
        self = AccountEdit(generation: key, alias: label)
    }
    func matches(_ key: String?) -> Bool { generation != nil && generation == key }
}

func refreshMessage(success: Bool, saved: Bool) -> String {
    if !success { return "갱신 실패 · 이전 기록" }
    return saved ? "10분마다 갱신" : "별칭 저장 실패"
}

// Plan overrides are keyed by provider and local registry generation, never row order.
// Anonymous quota groups have no durable identity and cannot carry a choice across scans.
struct PlanSettings {
    private(set) var revision = UUID()
    private var saved: [String:String] = [:]
    private var temporary: [String:String] = [:]
    static func read(_ directory: URL? = Currency.directory) -> Self {
        var result = Self()
        if let file = directory?.appendingPathComponent("plans.json"),
           let data = try? Data(contentsOf: file),
           let values = try? JSONDecoder().decode([String:String].self, from: data) {
            result.saved = values
        }
        return result
    }
    mutating func refresh() {
        revision = UUID()
        temporary.removeAll()
    }
    // User-created display profiles are independent of imported anonymous groups.
    var profiles: [PlanTarget] {
        saved.compactMap { key, value in
            guard key.hasPrefix("profile:"), ["Claude","Gemini"].contains(value) else { return nil }
            let code = String(key.dropFirst(8))
            guard code.range(of: "^[A-Z0-9]{6}$", options: .regularExpression) != nil else { return nil }
            return PlanTarget(revision: revision, service: value, generation: key)
        }.sorted { $0.generation < $1.generation }
    }
    mutating func addProfile(_ service: String, reserved: Set<String>, directory: URL? = Currency.directory) throws {
        guard ["Claude","Gemini"].contains(service) else { throw CocoaError(.fileWriteUnknown) }
        var code: String
        repeat {
            code = String((0..<6).map { _ in "ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789".randomElement()! })
        } while reserved.contains(code) || saved["profile:"+code] != nil ||
            !code.contains(where: \.isLetter) || !code.contains(where: \.isNumber)
        var next = saved
        next["profile:"+code] = service
        try persist(next, directory)
    }
    mutating func removeProfile(_ target: PlanTarget, directory: URL? = Currency.directory) throws {
        guard profiles.contains(target) else { throw CocoaError(.fileWriteUnknown) }
        var next = saved
        next[target.generation] = nil
        next[target.key] = nil
        try persist(next, directory)
    }
    private mutating func persist(_ next: [String:String], _ directory: URL?) throws {
        guard let file = directory?.appendingPathComponent("plans.json") else { throw CocoaError(.fileWriteUnknown) }
        try JSONEncoder().encode(next).write(to: file, options: .atomic)
        saved = next
    }
    func choice(_ target: PlanTarget) -> String? {
        guard revision == target.revision,
              let value = (target.durable ? saved : temporary)[target.key],
              target.options.contains(value) else { return nil }
        return value
    }
    mutating func apply(_ plan: String?, to target: PlanTarget, live: PlanTarget?,
                        directory: URL? = Currency.directory) throws {
        guard target.revision == revision, live == target,
              plan.map(target.options.contains) ?? true else { throw CocoaError(.validationMissingMandatoryProperty) }
        if !target.durable { temporary[target.key] = plan; return }
        var next = saved
        next[target.key] = plan
        try persist(next, directory)
    }
}

struct PlanTarget: Equatable {
    let revision: UUID
    let service: String
    let generation: String
    var key: String { service + ":" + generation }
    var profileCode: String { String(generation.dropFirst(8)) }
    var durable: Bool {
        if generation.hasPrefix("profile:") { return true }
        #if BETA
        return service == "Codex"
        #else
        return service != "Gemini"
        #endif
    }
    var options: [String] {
        switch service {
        case "Gemini": ["Free", "AI Plus", "AI Pro", "AI Ultra", "Business", "Enterprise"]
        case "Codex": ["Free", "Go", "Plus", "Pro", "Team", "Business", "Enterprise", "Edu"]
        default: ["Free", "Pro", "Max", "Team", "Enterprise"]
        }
    }
}
