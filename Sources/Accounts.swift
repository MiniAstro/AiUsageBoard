import SwiftUI

struct Accounts: View {
    @Binding var names: Names
    let rows: [Row?]
    let serviceAt: (Int) -> String
    let liveGeneration: (Int) -> String?
    let reserved: Set<String>
    var persistencePaused: Bool = false
    let dismiss: () -> Void
    @Environment(\.colorScheme) private var colorScheme
    @State private var selectedIndex = 0
    @State private var edit = AccountEdit()
    @State private var status = ""
    private var theme: ShadcnTheme { ShadcnTheme(scheme: colorScheme) }
    private var editableIndices: [Int] {
        rows.indices.filter { i in
            guard let row = rows[i], row.accountUnverified != true else { return false }
            return row.generation != nil && row.code != nil
        }
    }
    private var activeGenerations: Set<String> {
        Set(rows.compactMap { row -> String? in
            guard let row, row.accountUnverified != true, let gen = row.generation, !gen.isEmpty else { return nil }
            return gen
        })
    }
    var current: Row? { rows.indices.contains(selectedIndex) ? rows[selectedIndex] : nil }
    func reset() {
        if !editableIndices.contains(selectedIndex), let first = editableIndices.first {
            selectedIndex = first
        }
        edit.reset(current?.generation, label: names.title(selectedIndex, row: current))
        status = ""
    }
    func persist(_ new: Names, message: String) {
        guard edit.matches(liveGeneration(selectedIndex)) else { reset(); return }
        do {
            try new.save()
            names = new
            status = message
        } catch { status = "저장 실패 · 별칭 중복 확인" }
    }
    var body: some View {
        VStack(alignment: .leading, spacing: 14) {
            Text("계정 별칭 설정").font(.headline)
            if editableIndices.isEmpty {
                Text("감지된 계정이 없습니다. Claude Code, Codex 또는 Gemini CLI에 로그인한 뒤 새로고침하세요.")
                    .font(.caption)
                    .foregroundStyle(theme.mutedForeground)
                    .fixedSize(horizontal: false, vertical: true)
            } else {
                Picker("계정", selection: $selectedIndex) {
                    ForEach(editableIndices, id: \.self) { i in
                        let row = rows[i]
                        let svc = row?.sourceLabel ?? serviceAt(i)
                        let label = names.title(i, row: row)
                        Text("\(svc) · \(label)").tag(i)
                    }
                }
                HStack {
                    TextField("별칭 · 한글, 영문, 숫자 1~8자", text: $edit.alias)
                    Button("별칭 저장") {
                        var new = names
                        guard let row = current, let generation = row.generation, !reserved.contains(edit.alias),
                              !Names.reserved(edit.alias, registry: Currency.directory?.deletingLastPathComponent()
                                .appendingPathComponent("display-codes.json")) else {
                            status = "기본 코드와 중복되거나 계정 미확인"
                            return
                        }
                        guard new.setAlias(edit.alias, for: generation, activeGenerations: activeGenerations) else {
                            status = "저장 실패 · 다른 활성 계정과 별칭 중복"
                            return
                        }
                        persist(new, message: "저장됨")
                    }.disabled(persistencePaused || !Names.valid(edit.alias))
                    Button("초기화") {
                        var new = names
                        guard let generation = current?.generation else { return }
                        new.setAlias(nil, for: generation)
                        persist(new, message: "기본 코드로 복원됨")
                        edit.alias = current?.code ?? ""
                    }.disabled(persistencePaused || current?.generation == nil)
                }
                if persistencePaused {
                    Text("hash-salt 파일 오류로 별칭 저장이 일시 중단되었습니다. 메인 화면 안내에 따라 문제를 해결한 뒤 새로고침하세요.")
                        .font(.caption)
                        .foregroundStyle(theme.destructiveForeground)
                        .fixedSize(horizontal: false, vertical: true)
                } else {
                    Text("별칭은 이 Mac의 로컬 설정에만 저장되며 외부로 전송되지 않습니다.")
                        .font(.caption)
                        .foregroundStyle(theme.mutedForeground)
                }
            }
            HStack {
                Text(status).foregroundStyle(theme.mutedForeground)
                Spacer()
                Button("닫기") { dismiss() }.keyboardShortcut(.cancelAction)
            }
        }.padding(20).frame(width: 450).fixedSize(horizontal: false, vertical: true).background(theme.background).foregroundStyle(theme.foreground)
            .onAppear { reset() }
            .onChange(of: current?.generation) { _, _ in reset() }
            .onChange(of: selectedIndex) { _, _ in reset() }
    }
}
