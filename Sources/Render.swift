import SwiftUI

@main enum Render {
    @MainActor static func main() throws {
        _ = NSApplication.shared
        let snapshot = try JSONDecoder().decode(Snapshot.self, from: FileHandle.standardInput.readDataToEndOfFile())
        let directory = URL(fileURLWithPath: CommandLine.arguments[2])
        let rate = Rate.load(directory)
        for requested in [false, true] {
            if requested && rate == nil { continue }
            let currency = Currency(rate: rate, requested: requested)
            for masked in [false, true] {
                var samples: [String: String] = [:]
                if masked {
                    for i in 0..<min(6,snapshot.rows.count) {
                        if let key = snapshot.rows[i]?.generation {
                            samples["\(i):\(key)"] = "xx•••\(i)@xx••••.xx"
                        }
                    }
                }
                for dark in [true, false] {
                let board = Board(snapshot: snapshot, now: Date().timeIntervalSince1970,
                                  currency: currency, names: Names(), displayActive: masked, labels: samples, plansReady: true)
                    .padding(18).frame(width: 600).fixedSize(horizontal: false, vertical: true)
                    .background(dark ? Color(white: 0.09) : .white).environment(\.colorScheme, dark ? .dark : .light)
                let renderer = ImageRenderer(content: board)
                renderer.scale = 2
                guard let image = renderer.cgImage,
                      let data = NSBitmapImageRep(cgImage: image).representation(using: .png, properties: [:])
                else { throw CocoaError(.fileWriteUnknown) }
                let path = CommandLine.arguments[1] + "/panel-" + (dark ? "dark-" : "") + currency.code + (masked ? "-example.png" : ".png")
                try data.write(to: URL(fileURLWithPath: path))
                }
            }
        }
    }
}
