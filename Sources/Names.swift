import Foundation

struct Names: Codable {
    var version: Int? = 3
    var labels: [String] = []
    var bindings: [String]? = []
    var custom: [String: String]? = nil

    var allCustomLabels: [String] {
        labels.filter { !$0.isEmpty } + (custom?.values.filter { !$0.isEmpty } ?? [])
    }

    static func read(_ directory: URL? = Currency.directory) -> Self {
        guard let file = directory?.appendingPathComponent("names.json"),
              let data = try? Data(contentsOf: file),
              var names = try? JSONDecoder().decode(Names.self, from: data),
              names.labels.allSatisfy({ $0.isEmpty || valid($0) }),
              (names.custom?.values.allSatisfy({ $0.isEmpty || valid($0) }) ?? true)
        else { return Self() }
        if names.version != 3 {
            names.bindings = Array(repeating: "", count: names.labels.count)
            names.version = 3
        }
        guard names.bindings?.count == names.labels.count else { return Self() }
        return names
    }
    mutating func bind(_ rows: [Row?]) {
        guard var currentBindings = bindings, currentBindings.count == labels.count else { return }
        for i in labels.indices where !labels[i].isEmpty && currentBindings[i] == "" {
            if rows.indices.contains(i),
               let row = rows[i],
               row.service == nil || row.service == "Claude",
               let key = row.generation {
                currentBindings[i] = key
            }
        }
        bindings = currentBindings
    }
    func activeAliasConflict(_ alias: String, for generation: String, activeGenerations: Set<String>) -> Bool {
        if let custom {
            for (key, value) in custom where key != generation && value == alias && activeGenerations.contains(key) {
                return true
            }
        }
        if let bindings, bindings.count == labels.count {
            for i in labels.indices where labels[i] == alias {
                let bound = bindings[i]
                if !bound.isEmpty && bound != generation && activeGenerations.contains(bound) {
                    return true
                }
            }
        }
        return false
    }
    @discardableResult
    mutating func setAlias(_ alias: String?, for generation: String, activeGenerations: Set<String>) -> Bool {
        if let alias, !alias.isEmpty {
            if activeAliasConflict(alias, for: generation, activeGenerations: activeGenerations) {
                return false
            }
            if var map = custom {
                for (key, value) in map where key != generation && value == alias && !activeGenerations.contains(key) {
                    map.removeValue(forKey: key)
                }
                custom = map.isEmpty ? nil : map
            }
            if var currentBindings = bindings, currentBindings.count == labels.count {
                for i in labels.indices where labels[i] == alias {
                    let bound = currentBindings[i]
                    if bound.isEmpty || (bound != generation && !activeGenerations.contains(bound)) {
                        labels[i] = ""
                        currentBindings[i] = ""
                    }
                }
                bindings = currentBindings
            }
        }
        setAlias(alias, for: generation)
        return true
    }
    mutating func setAlias(_ alias: String?, for generation: String) {
        if var currentBindings = bindings, currentBindings.count == labels.count {
            for i in labels.indices where currentBindings[i] == generation {
                labels[i] = ""
                currentBindings[i] = ""
            }
            bindings = currentBindings
        }
        var map = custom ?? [:]
        if let alias, !alias.isEmpty {
            map[generation] = alias
        } else {
            map.removeValue(forKey: generation)
        }
        custom = map.isEmpty ? nil : map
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
        try FileManager.default.setAttributes([.posixPermissions: 0o600], ofItemAtPath: file.path)
    }
    func title(_ i: Int, row: Row?) -> String {
        guard let row, let generation = row.generation, let code = row.code else { return "—" }
        if let alias = custom?[generation], !alias.isEmpty { return alias }
        if i < labels.count, let bindings, i < bindings.count, bindings[i] == generation, !labels[i].isEmpty { return labels[i] }
        return code
    }
}

struct DisplayGate {
    private(set) var ready = false
    mutating func refresh() { ready = false }
    mutating func finish(success: Bool) { ready = success }
}

struct AccountEdit {
    var generation: String?
    var alias = ""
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
// Unverified quota groups have no durable identity and cannot carry a choice across scans.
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
    // User-created display profiles are independent of imported unverified groups.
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
        try FileManager.default.setAttributes([.posixPermissions: 0o600], ofItemAtPath: file.path)
        saved = next
    }
    func choice(_ target: PlanTarget) -> String? {
        guard revision == target.revision,
              let value = (target.durable ? saved : temporary)[target.key],
              target.options.contains(value) else { return nil }
        return value
    }
    mutating func apply(_ plan: String?, to target: PlanTarget, live: PlanTarget?,
                        directory: URL? = Currency.directory,
                        persistencePaused: Bool = false) throws {
        guard target.revision == revision, live == target,
              plan.map(target.options.contains) ?? true else { throw CocoaError(.validationMissingMandatoryProperty) }
        if persistencePaused && !target.generation.hasPrefix("profile:") {
            throw CocoaError(.fileWriteNoPermission)
        }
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
        return true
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
