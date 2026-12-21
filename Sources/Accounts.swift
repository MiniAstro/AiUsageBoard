import SwiftUI
import Security

// Only the host has this private access group. Never fall back to the file keychain.
enum AddressBook {
    static var group: String {
        (Bundle.main.object(forInfoDictionaryKey: "AddressGroup") as? String) ?? ""
    }
    static var available: Bool {
        guard !group.isEmpty, let task = SecTaskCreateFromSelf(nil),
              let groups = SecTaskCopyValueForEntitlement(task, "keychain-access-groups" as CFString, nil) as? [String] else { return false }
        return groups == [group]
    }
    static func query(_ account: String) -> [String: Any] {
        [kSecUseDataProtectionKeychain as String: true,
         kSecClass as String: kSecClassGenericPassword,
         kSecAttrService as String: "local.personal.UsageBoard.protected.v2",
         kSecAttrAccessGroup as String: group,
         kSecAttrAccount as String: account,
         kSecAttrSynchronizable as String: false]
    }
    static func add(_ address: String, account: String) -> OSStatus {
        guard available else { return errSecMissingEntitlement }
        var item = query(account)
        item[kSecAttrAccessible as String] = kSecAttrAccessibleWhenUnlockedThisDeviceOnly
        item[kSecValueData as String] = Data(address.utf8)
        return SecItemAdd(item as CFDictionary, nil)
    }
    static func reveal(_ account: String) -> String? {
        guard available else { return nil }
        var item = query(account)
        item[kSecReturnData as String] = true
        item[kSecReturnAttributes as String] = true
        var value: CFTypeRef?
        guard SecItemCopyMatching(item as CFDictionary, &value) == errSecSuccess,
              let result = value as? [String: Any],
              result[kSecAttrAccessible as String] as? String == kSecAttrAccessibleWhenUnlockedThisDeviceOnly as String,
              result[kSecAttrSynchronizable as String] as? Bool != true,
              result[kSecAttrAccessGroup as String] as? String == group,
              let data = result[kSecValueData as String] as? Data else { return nil }
        return String(data: data, encoding: .utf8)
    }
    // Synthetic item only, with a fresh namespace. No real slot can be overwritten or removed.
    static func check() -> Int32 {
        let account = "check-" + UUID().uuidString
        let synthetic = UUID().uuidString + String(UnicodeScalar(64)!) + "example.invalid"
        let status = add(synthetic, account: account)
        guard status == errSecSuccess else { return status }
        let matches = reveal(account) == synthetic
        let removal = SecItemDelete(query(account) as CFDictionary)
        guard removal == errSecSuccess else { return removal }
        guard SecItemCopyMatching(query(account) as CFDictionary, nil) == errSecItemNotFound else { return -1 }
        return matches ? 0 : -2
    }
}

struct Accounts: View {
    @Binding var names: Names
    let rows: [Row?]
    let liveGeneration: (Int) -> String?
    let reserved: Set<String>
    let dismiss: () -> Void
    @Environment(\.colorScheme) private var colorScheme
    @State private var selectedIndex = 0
    @State private var edit = AccountEdit()
    @State private var status = ""
    @State private var timeout: Task<Void, Never>?
    private var theme: ShadcnTheme { ShadcnTheme(scheme: colorScheme) }
    private var claudeIndices: [Int] {
        let hasFixed = rows.contains { $0?.fixedSlot != nil }
        if hasFixed {
            let extra = rows.indices.filter { i in
                i >= 6 && rows[i]?.service == "Claude"
            }
            return Array(0..<min(6, rows.count)) + extra
        }
        return rows.indices.filter { i in
            guard let row = rows[i] else { return false }
            return row.service == "Claude" || (row.service == nil && i < 6)
        }
    }
    var current: Row? { rows.indices.contains(selectedIndex) ? rows[selectedIndex] : nil }
    var account: String { "binding-" + (current?.generation ?? "missing") }
    func hide() {
        timeout?.cancel()
        edit.draft = ""
        edit.revealed = ""
    }
    func reset() {
        hide()
        if !claudeIndices.contains(selectedIndex), let first = claudeIndices.first {
            selectedIndex = first
        }
        edit.reset(current?.generation, label: names.title(selectedIndex, row: current))
        status = ""
    }
    func persist(_ new: Names) {
        guard edit.matches(liveGeneration(selectedIndex)) else { reset(); return }
        do {
            try new.save()
            names = new
            status = "저장됨"
        } catch { status = "저장 실패 · 별칭 중복 확인" }
    }
    var body: some View {
        VStack(alignment: .leading, spacing: 14) {
            Text("Claude 계정 설정").font(.headline)
            if claudeIndices.isEmpty {
                Text("감지된 Claude 계정이 없습니다. Claude Code에 로그인하거나 TeamAI를 설정한 뒤 새로고침하세요.")
                    .font(.caption)
                    .foregroundStyle(theme.mutedForeground)
                    .fixedSize(horizontal: false, vertical: true)
            } else {
                Picker("계정", selection: $selectedIndex) {
                    ForEach(claudeIndices, id: \.self) { i in
                        let row = rows.indices.contains(i) ? rows[i] : nil
                        let label = names.title(i, row: row)
                        let suffix = row?.sourceLabel.map { " (\($0))" } ?? ""
                        Text(label + suffix).tag(i)
                    }
                }
                HStack {
                    TextField("별칭 · 한글, 영문, 숫자 1~8자", text: $edit.alias)
                    Button("별칭 저장") {
                        var new = names
                        guard let row = current, let generation = row.generation, !reserved.contains(edit.alias),
                              !Names.reserved(edit.alias, registry: Currency.directory?.deletingLastPathComponent()
                                .appendingPathComponent("display-codes.json")) else {
                            status = "기본 별칭과 중복되거나 계정 미확인"
                            return
                        }
                        let fixed = row.fixedSlot ?? (row.service == nil && selectedIndex < 6 ? selectedIndex : nil)
                        if let fixed, fixed < 6 {
                            new.bindings?[fixed] = generation
                            new.labels[fixed] = edit.alias
                        } else {
                            var map = new.custom ?? [:]
                            map[generation] = edit.alias
                            new.custom = map
                        }
                        persist(new)
                    }.disabled(!Names.valid(edit.alias))
                }
                Divider()
                if AddressBook.available && current?.generation != nil {
                Text("이메일은 이 Mac의 키체인에만 등록됩니다. 표의 가린 이메일은 TeamAI에서 따로 확인합니다.").font(.caption)
                HStack {
                    SecureField("직접 확인한 이메일", text: $edit.draft)
                    Button("등록") {
                        defer { edit.draft = "" }
                        guard edit.matches(liveGeneration(selectedIndex)) else { reset(); return }
                        guard AddressBook.add(edit.draft, account: account) == errSecSuccess else {
                            status = "등록 실패 · 기존 항목 또는 키체인 확인"
                            return
                        }
                        status = "등록됨"
                    }.disabled(edit.draft.count > 254 || edit.draft.range(of: #"^[^@\s]+@[^@\s]+\.[^@\s]+$"#, options: .regularExpression) == nil)
                }
                HStack {
                    Button(edit.revealed.isEmpty ? "10초간 보기" : "숨기기") {
                        let show = edit.revealed.isEmpty
                        hide()
                        guard show, edit.matches(liveGeneration(selectedIndex)), NSApp.isActive, let address = AddressBook.reveal(account), NSApp.isActive else {
                            status = show ? "등록된 주소를 열 수 없습니다" : ""
                            return
                        }
                        guard edit.matches(liveGeneration(selectedIndex)) else { reset(); return }
                        edit.revealed = address
                        timeout = Task { @MainActor in
                            try? await Task.sleep(for: .seconds(10))
                            if !Task.isCancelled { hide() }
                        }
                    }
                    Text(verbatim: edit.matches(current?.generation) ? edit.revealed : "").privacySensitive()
                }
                } else {
                    Text("보호된 키체인 권한이 없어 이메일 등록 기능은 비활성화되어 있습니다.").font(.caption)
                        .foregroundStyle(theme.mutedForeground)
                }
            }
            HStack {
                Text(status).foregroundStyle(theme.mutedForeground)
                Spacer()
                Button("닫기") { hide(); dismiss() }.keyboardShortcut(.cancelAction)
            }
        }.padding(20).frame(width: 450).background(theme.background).foregroundStyle(theme.foreground)
            .onAppear { reset() }.onDisappear { hide() }
            .onChange(of: current?.generation) { _, _ in reset() }
            .onChange(of: selectedIndex) { _, _ in reset() }
            .onReceive(NotificationCenter.default.publisher(for: NSApplication.willResignActiveNotification)) { _ in hide() }
            .onReceive(NSWorkspace.shared.notificationCenter.publisher(for: NSWorkspace.screensDidSleepNotification)) { _ in hide() }
            .onReceive(DistributedNotificationCenter.default().publisher(for: Notification.Name("com.apple.screenIsLocked"))) { _ in hide() }
    }
}
