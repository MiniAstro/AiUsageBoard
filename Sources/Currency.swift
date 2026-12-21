import Foundation

struct Rate: Codable, Equatable {
    let day: String
    let won: Double
    var valid: Bool {
        let formatter = DateFormatter()
        formatter.locale = Locale(identifier: "en_US_POSIX")
        formatter.dateFormat = "yyyy-MM-dd"
        guard let date = formatter.date(from: day), formatter.string(from: date) == day else { return false }
        return date <= Date() && won.isFinite && won > 0 && won < 100000
    }
    static func load(_ directory: URL?) -> Rate? {
        guard let file = directory?.appendingPathComponent("ecb.json"),
              let data = try? Data(contentsOf: file),
              let rate = try? JSONDecoder().decode(Rate.self, from: data), rate.valid else { return nil }
        return rate
    }
    static func parse(_ data: Data) -> Rate? {
        guard let doc = try? XMLDocument(data: data, options: .nodeLoadExternalEntitiesNever),
              let group = try? doc.nodes(forXPath: "//*[@time]").first as? XMLElement,
              let day = group.attribute(forName: "time")?.stringValue else { return nil }
        func value(_ code: String) -> Double? {
            guard let node = try? group.nodes(forXPath: "./*[@currency='\(code)']").first as? XMLElement,
                  let raw = node.attribute(forName: "rate")?.stringValue else { return nil }
            return Double(raw)
        }
        guard let usd = value("USD"), let krw = value("KRW"), usd > 0 else { return nil }
        let rate = Rate(day: day, won: krw/usd)
        return rate.valid ? rate : nil
    }
    static func update(_ directory: URL?) async -> Bool {
        guard let file = directory?.appendingPathComponent("ecb.json"),
              let url = URL(string: "https://www.ecb.europa.eu/stats/eurofxref/eurofxref-daily.xml") else { return false }
        let session = URLSession(configuration: .ephemeral)
        defer { session.finishTasksAndInvalidate() }
        do {
            let (data, response) = try await session.data(for: URLRequest(url: url, timeoutInterval: 8))
            guard (response as? HTTPURLResponse)?.statusCode == 200, data.count < 100000,
                  let rate = parse(data), rate.day >= (load(directory)?.day ?? "") else { return false }
            try JSONEncoder().encode(rate).write(to: file, options: .atomic)
            return true
        } catch { return false }
    }
}

enum CurrencyToggleDecision: Equatable {
    case switchedToUSD
    case switchedToKRW
    case fetchRateForKRW
    case alreadyFetchingRate
}

struct Currency {
    static var directory: URL? {
        guard let root = FileManager.default.urls(for: .applicationSupportDirectory, in: .userDomainMask).first else { return nil }
        #if BETA
        let url = root.appendingPathComponent("UsageBoardBeta", isDirectory: true)
        #else
        let url = root.appendingPathComponent("UsageBoard/Menu", isDirectory: true)
        #endif
        do {
            try FileManager.default.createDirectory(at: url, withIntermediateDirectories: true,
                                                    attributes: [.posixPermissions: 0o700])
            return url
        } catch { return nil }
    }
    let rate: Rate?
    let requested: Bool
    var useWon: Bool { requested && rate != nil }
    var code: String { useWon ? "KRW" : "USD" }
    static func read(_ directory: URL? = Currency.directory) -> Self {
        let path = directory?.appendingPathComponent("currency")
        return Self(rate: Rate.load(directory), requested: path.flatMap { try? String(contentsOf: $0, encoding: .utf8) } == "KRW")
    }
    static func setRequested(_ krw: Bool, _ directory: URL? = Currency.directory) throws {
        guard let path = directory?.appendingPathComponent("currency") else { throw CocoaError(.fileWriteUnknown) }
        try (krw ? "KRW" : "USD").write(to: path, atomically: true, encoding: .utf8)
    }
    static func toggle(_ directory: URL? = Currency.directory) throws {
        try setRequested(!read(directory).requested, directory)
    }
    static func toggleForUI(
        _ directory: URL? = Currency.directory,
        isFetchingRate: Bool = false
    ) throws -> (currency: Self, decision: CurrencyToggleDecision) {
        let current = read(directory)
        if current.useWon {
            try setRequested(false, directory)
            return (read(directory), .switchedToUSD)
        }
        if current.requested && current.rate == nil {
            return (current, isFetchingRate ? .alreadyFetchingRate : .fetchRateForKRW)
        }
        try setRequested(true, directory)
        let next = read(directory)
        if next.rate == nil {
            return (next, isFetchingRate ? .alreadyFetchingRate : .fetchRateForKRW)
        }
        return (next, .switchedToKRW)
    }
    func amount(_ value: Double) -> String {
        if useWon, let rate {
            let won = (value * rate.won).rounded()
            if value > 0 && won == 0 { return "<₩1" }
            return "₩" + won.formatted(.number.precision(.fractionLength(0)).locale(Locale(identifier: "ko_KR")))
        }
        return value > 0 && value < 0.01 ? "<$0.01" : String(format: "$%.2f", value)
    }
}
