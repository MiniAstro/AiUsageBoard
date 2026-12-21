import Foundation
import SwiftUI

struct QuotaSample: Codable, Equatable {
    let at: Double
    let rem: Double
}

enum ForecastWindow: String, CaseIterable, Equatable {
    case fiveHour
    case weekly

    var label: String {
        switch self {
        case .fiveHour: "5시간"
        case .weekly: "주간"
        }
    }

    var windowSeconds: TimeInterval {
        switch self {
        case .fiveHour: 18_000
        case .weekly: 604_800
        }
    }

    var preferredLookback: TimeInterval {
        switch self {
        case .fiveHour: 5_400     // 90 minutes
        case .weekly: 86_400      // 24 hours
        }
    }

    var liveMinSpan: TimeInterval {
        switch self {
        case .fiveHour: 600       // 10 minutes
        case .weekly: 1_800       // 30 minutes
        }
    }

    var fallbackMinElapsed: TimeInterval {
        switch self {
        case .fiveHour: 600       // 10 minutes
        case .weekly: 3_600       // 1 hour
        }
    }

    var resetMargin: TimeInterval {
        switch self {
        case .fiveHour: 300       // 5 minutes
        case .weekly: 1_800       // 30 minutes
        }
    }

    var dangerSoonThreshold: TimeInterval {
        switch self {
        case .fiveHour: 3_600     // 1 hour
        case .weekly: 43_200      // 12 hours
        }
    }

    static func from(windowSeconds: TimeInterval) -> ForecastWindow {
        windowSeconds >= 86_400 ? .weekly : .fiveHour
    }
}

enum ForecastSource: Equatable {
    case live
    case windowAverage
    case none

    var badgeText: String? {
        switch self {
        case .live: "실시간 속도"
        case .windowAverage: "구간 평균"
        case .none: nil
        }
    }
}

enum ForecastStatus: Equatable {
    case exhausted
    case danger
    case warning
    case comfortable
    case idle
}

struct BurnForecast: Equatable {
    let window: ForecastWindow
    let windowSeconds: TimeInterval
    let status: ForecastStatus
    let source: ForecastSource
    let remainingPct: Double
    let idealRemainingPct: Double?
    let burnRatePerHour: Double?
    let etaDate: Date?
    let projectedAtResetPct: Double?
    let resetAt: Date?
    let windowStart: Date?
    let now: Date
    let sanitizedSamples: [QuotaSample]

    static func compute(
        remainingPct: Double?,
        resetAt: Date?,
        windowSeconds: TimeInterval,
        measuredAt: Date?,
        now: Date,
        displayState: QuotaDisplayState,
        history: [QuotaSample]
    ) -> BurnForecast? {
        // Safety guard: hide forecast for unconfirmed, unmeasured, stale, or expired states.
        // Note: 0% exhausted with future reset resolves to `.measured(limit)` in QuotaDisplayState.
        guard case .measured = displayState else { return nil }
        guard let rawRem = remainingPct, rawRem.isFinite else { return nil }
        guard windowSeconds > 0, windowSeconds.isFinite else { return nil }
        guard let resetAt, resetAt > now else { return nil }

        let window = ForecastWindow.from(windowSeconds: windowSeconds)
        let currentRem = min(100.0, max(0.0, rawRem))
        let remainingTime = resetAt.timeIntervalSince(now)
        let idealRemainingPct = min(100.0, max(0.0, (remainingTime / windowSeconds) * 100.0))
        let windowStart = resetAt.addingTimeInterval(-windowSeconds)
        let windowStartEpoch = windowStart.timeIntervalSince1970
        let nowEpoch = now.timeIntervalSince1970

        // Observation timestamp for the current remaining %, clamped to [windowStart, now].
        let currentAt: Double
        if let measuredAt {
            currentAt = min(nowEpoch, max(windowStartEpoch, measuredAt.timeIntervalSince1970))
        } else {
            currentAt = nowEpoch
        }

        // Filter valid history samples within [windowStart, currentAt] and sort chronologically
        // so future history points cannot mix with an earlier measuredAt observation.
        var filtered: [QuotaSample] = history.compactMap { sample in
            guard sample.at.isFinite, sample.rem.isFinite else { return nil }
            guard sample.at >= windowStartEpoch, sample.at <= currentAt else { return nil }
            return QuotaSample(at: sample.at, rem: min(100.0, max(0.0, sample.rem)))
        }
        filtered.sort { $0.at < $1.at }

        // Deduplicate identical timestamps (keep latest sample for that timestamp).
        var deduped: [QuotaSample] = []
        deduped.reserveCapacity(filtered.count + 1)
        for sample in filtered {
            if let last = deduped.last, abs(sample.at - last.at) < 0.001 {
                deduped[deduped.count - 1] = sample
            } else {
                deduped.append(sample)
            }
        }

        // Ensure current observation is included consistently at the tail.
        if let last = deduped.last {
            if abs(last.at - currentAt) < 1.0 {
                deduped[deduped.count - 1] = QuotaSample(at: max(last.at, currentAt), rem: currentRem)
            } else {
                deduped.append(QuotaSample(at: currentAt, rem: currentRem))
            }
        } else {
            deduped.append(QuotaSample(at: currentAt, rem: currentRem))
        }

        // Guard against mid-window reset or correction jumps (+15% or more): keep only post-jump samples.
        var lastJumpIndex = 0
        if deduped.count >= 2 {
            for idx in 1..<deduped.count {
                if deduped[idx].rem - deduped[idx - 1].rem >= 15.0 {
                    lastJumpIndex = idx
                }
            }
        }
        let sanitized = Array(deduped[lastJumpIndex...])
        let hadJump = lastJumpIndex > 0

        // Exhausted quota (0% remaining with future reset).
        if currentRem <= 0.01 {
            return BurnForecast(
                window: window,
                windowSeconds: windowSeconds,
                status: .exhausted,
                source: .none,
                remainingPct: 0,
                idealRemainingPct: idealRemainingPct,
                burnRatePerHour: nil,
                etaDate: nil,
                projectedAtResetPct: 0,
                resetAt: resetAt,
                windowStart: windowStart,
                now: now,
                sanitizedSamples: sanitized
            )
        }

        // Stage 1: Live snapshot slope.
        var burnRate: Double? = nil
        var source: ForecastSource = .none
        var observedFullQuietLookback = false

        if sanitized.count >= 2, let last = sanitized.last {
            let recent = sanitized.filter { last.at - $0.at <= window.preferredLookback }
            let anchor: QuotaSample?
            if let firstRecent = recent.first, last.at - firstRecent.at >= window.liveMinSpan {
                anchor = firstRecent
            } else if let firstAll = sanitized.first, last.at - firstAll.at >= window.liveMinSpan {
                anchor = firstAll
            } else {
                anchor = nil
            }
            if let anchor {
                let span = last.at - anchor.at
                let deltaUsed = anchor.rem - last.rem
                let deltaHours = span / 3600.0
                if deltaUsed >= 1.0 && deltaHours > 0 {
                    burnRate = deltaUsed / deltaHours
                    source = .live
                } else if let firstAll = sanitized.first,
                          last.at - firstAll.at >= window.preferredLookback {
                    observedFullQuietLookback = true
                }
            }
        }

        // Stage 2: Window-average fallback when live snapshot rate isn't available yet.
        if burnRate == nil && !hadJump && !observedFullQuietLookback {
            let elapsed = now.timeIntervalSince(windowStart)
            let used = 100.0 - currentRem
            if elapsed >= window.fallbackMinElapsed && used >= 1.0 {
                burnRate = used / (elapsed / 3600.0)
                source = .windowAverage
            }
        }

        guard let rate = burnRate, rate.isFinite, rate > 1e-6 else {
            return BurnForecast(
                window: window,
                windowSeconds: windowSeconds,
                status: .idle,
                source: .none,
                remainingPct: currentRem,
                idealRemainingPct: idealRemainingPct,
                burnRatePerHour: nil,
                etaDate: nil,
                projectedAtResetPct: currentRem,
                resetAt: resetAt,
                windowStart: windowStart,
                now: now,
                sanitizedSamples: sanitized
            )
        }

        let etaSeconds = (currentRem / rate) * 3600.0
        let cappedEtaSeconds = min(etaSeconds, windowSeconds * 100.0)
        let etaDate = now.addingTimeInterval(cappedEtaSeconds)

        if etaSeconds < remainingTime - window.resetMargin {
            let isDanger = etaSeconds <= window.dangerSoonThreshold || etaSeconds <= remainingTime * 0.80
            return BurnForecast(
                window: window,
                windowSeconds: windowSeconds,
                status: isDanger ? .danger : .warning,
                source: source,
                remainingPct: currentRem,
                idealRemainingPct: idealRemainingPct,
                burnRatePerHour: rate,
                etaDate: etaDate,
                projectedAtResetPct: 0,
                resetAt: resetAt,
                windowStart: windowStart,
                now: now,
                sanitizedSamples: sanitized
            )
        }

        let projected = max(0.0, min(100.0, currentRem - rate * (remainingTime / 3600.0)))
        return BurnForecast(
            window: window,
            windowSeconds: windowSeconds,
            status: .comfortable,
            source: source,
            remainingPct: currentRem,
            idealRemainingPct: idealRemainingPct,
            burnRatePerHour: rate,
            etaDate: etaDate,
            projectedAtResetPct: projected,
            resetAt: resetAt,
            windowStart: windowStart,
            now: now,
            sanitizedSamples: sanitized
        )
    }

    static func compute(
        limit: Limit?,
        window: ForecastWindow,
        measuredAt: Double?,
        now: Double,
        history: [QuotaSample]?
    ) -> BurnForecast? {
        let state = QuotaDisplayState.resolve(limit: limit, at: measuredAt, now: now)
        let resetDate = limit?.reset.map { Date(timeIntervalSince1970: $0) }
        let measuredDate = measuredAt.map { Date(timeIntervalSince1970: $0) }
        return compute(
            remainingPct: limit?.left,
            resetAt: resetDate,
            windowSeconds: window.windowSeconds,
            measuredAt: measuredDate,
            now: Date(timeIntervalSince1970: now),
            displayState: state,
            history: history ?? []
        )
    }

    var rateText: String? {
        guard let rate = burnRatePerHour, rate > 0 else { return nil }
        switch window {
        case .fiveHour:
            return String(format: "%.1f%%/시간", rate)
        case .weekly:
            return String(format: "%.1f%%/일", rate * 24.0)
        }
    }

    func compactSummary(calendar: Calendar = .current) -> String {
        switch status {
        case .exhausted:
            if let resetAt {
                let dur = Self.formatDuration(resetAt.timeIntervalSince(now))
                return "소진됨 · \(dur) 뒤 초기화"
            }
            return "소진됨"
        case .idle:
            return remainingPct >= 99.0 ? "여유" : "초기화까지 여유"
        case .comfortable:
            let pct = Int((projectedAtResetPct ?? remainingPct).rounded())
            return "초기화까지 여유 (~\(pct)%)"
        case .warning, .danger:
            guard let etaDate else { return "초기화 전 소진 예상" }
            let etaSec = max(0, etaDate.timeIntervalSince(now))
            let totalMin = max(1, Int((etaSec / 60.0).rounded()))
            if totalMin < 60 {
                return "\(totalMin)분 뒤 소진 예상"
            }
            if calendar.isDate(etaDate, inSameDayAs: now) {
                return "오늘 \(Self.formatHHmm(etaDate, calendar: calendar)) 소진 예상"
            }
            if let tomorrow = calendar.date(byAdding: .day, value: 1, to: now),
               calendar.isDate(etaDate, inSameDayAs: tomorrow) {
                return "내일 \(Self.formatHHmm(etaDate, calendar: calendar)) 소진 예상"
            }
            if window == .weekly {
                let wd = Self.koreanWeekday(etaDate, calendar: calendar)
                return "\(wd) \(Self.formatHHmm(etaDate, calendar: calendar)) 소진 예상"
            }
            return "\(Self.formatMonthDayHHmm(etaDate, calendar: calendar)) 소진 예상"
        }
    }

    static func formatDuration(_ seconds: TimeInterval) -> String {
        let totalMin = max(1, Int((max(0, seconds) / 60.0).rounded()))
        if totalMin < 60 {
            return "\(totalMin)분"
        }
        if totalMin < 1440 {
            let h = totalMin / 60
            let m = totalMin % 60
            return m > 0 ? "\(h)시간 \(m)분" : "\(h)시간"
        }
        let d = totalMin / 1440
        let h = (totalMin % 1440) / 60
        return h > 0 ? "\(d)일 \(h)시간" : "\(d)일"
    }

    static func formatHHmm(_ date: Date, calendar: Calendar) -> String {
        let c = calendar.dateComponents([.hour, .minute], from: date)
        return String(format: "%02d:%02d", c.hour ?? 0, c.minute ?? 0)
    }

    static func formatMonthDay(_ date: Date, calendar: Calendar) -> String {
        let c = calendar.dateComponents([.month, .day], from: date)
        return "\(c.month ?? 1)/\(c.day ?? 1)"
    }

    static func formatMonthDayHHmm(_ date: Date, calendar: Calendar) -> String {
        let c = calendar.dateComponents([.month, .day, .hour, .minute], from: date)
        return String(format: "%d/%d %02d:%02d", c.month ?? 1, c.day ?? 1, c.hour ?? 0, c.minute ?? 0)
    }

    static func koreanWeekday(_ date: Date, calendar: Calendar) -> String {
        let names = ["일", "월", "화", "수", "목", "금", "토"]
        let idx = max(0, min(6, calendar.component(.weekday, from: date) - 1))
        return names[idx]
    }
}

struct BurnForecastDrawer: View {
    let shortForecast: BurnForecast?
    let weekForecast: BurnForecast?
    let brand: ServiceBrand
    let theme: ShadcnTheme
    @Binding var selectedWindow: ForecastWindow

    private var activeForecast: BurnForecast? {
        selectedWindow == .fiveHour ? shortForecast : weekForecast
    }

    private func statusColor(_ status: ForecastStatus) -> Color {
        switch status {
        case .danger, .exhausted: theme.destructiveForeground
        case .warning: theme.warning
        case .comfortable: theme.success
        case .idle: theme.mutedForeground
        }
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            // Drawer Header: window switch + burn rate + source badge + headline
            HStack(spacing: 8) {
                HStack(spacing: 2) {
                    ForEach(ForecastWindow.allCases, id: \.self) { option in
                        let active = selectedWindow == option
                        Button {
                            selectedWindow = option
                        } label: {
                            Text(option.label)
                                .font(.system(size: 10.5, weight: active ? .semibold : .medium))
                                .foregroundStyle(active ? theme.foreground : theme.mutedForeground)
                                .padding(.horizontal, 8)
                                .padding(.vertical, 3)
                                .background(active ? theme.card : .clear, in: RoundedRectangle(cornerRadius: 5, style: .continuous))
                                .overlay(
                                    RoundedRectangle(cornerRadius: 5, style: .continuous)
                                        .strokeBorder(active ? theme.border : .clear, lineWidth: 1)
                                )
                                .contentShape(Rectangle())
                        }
                        .buttonStyle(.plain)
                    }
                }
                .padding(2)
                .background(theme.background.opacity(theme.isDark ? 0.55 : 0.8), in: RoundedRectangle(cornerRadius: 6, style: .continuous))
                .overlay(RoundedRectangle(cornerRadius: 6, style: .continuous).strokeBorder(theme.border, lineWidth: 1))

                if let forecast = activeForecast {
                    if let rate = forecast.rateText {
                        Text(rate)
                            .font(.system(size: 11, weight: .semibold).monospacedDigit())
                            .foregroundStyle(theme.foreground)
                    } else if forecast.status == .exhausted {
                        Text("0% 소진")
                            .font(.system(size: 11, weight: .semibold).monospacedDigit())
                            .foregroundStyle(theme.destructiveForeground)
                    } else {
                        Text("소진 없음")
                            .font(.system(size: 11, weight: .medium))
                            .foregroundStyle(theme.mutedForeground)
                    }

                    if let badge = forecast.source.badgeText {
                        Text(badge)
                            .font(.system(size: 9.5, weight: .medium))
                            .foregroundStyle(theme.mutedForeground)
                            .padding(.horizontal, 5)
                            .padding(.vertical, 2)
                            .background(theme.card, in: Capsule(style: .continuous))
                            .overlay(Capsule(style: .continuous).strokeBorder(theme.border, lineWidth: 1))
                    }

                    Spacer(minLength: 4)

                    Text(forecast.compactSummary())
                        .font(.system(size: 11, weight: .semibold).monospacedDigit())
                        .foregroundStyle(statusColor(forecast.status))
                        .lineLimit(1)
                        .minimumScaleFactor(0.85)
                } else {
                    Spacer(minLength: 4)
                    Text("예측 데이터 없음")
                        .font(.system(size: 11))
                        .foregroundStyle(theme.mutedForeground)
                }
            }

            if let forecast = activeForecast {
                BurnChartView(forecast: forecast, brand: brand, theme: theme)
                    .frame(height: 118)

                // Compact legend
                HStack(spacing: 12) {
                    legendSwatch(color: brand.color(dark: theme.isDark), dashed: false, label: "실제 잔여")
                    legendSwatch(color: theme.mutedForeground.opacity(0.65), dashed: true, label: "적정 페이스")
                    if forecast.status != .exhausted {
                        legendSwatch(color: predictionLineColor(forecast.status), dashed: true, label: "예측 곡선")
                    }
                    if forecast.status == .danger || forecast.status == .warning || forecast.status == .exhausted {
                        HStack(spacing: 4) {
                            RoundedRectangle(cornerRadius: 2, style: .continuous)
                                .fill(theme.destructive.opacity(theme.isDark ? 0.35 : 0.25))
                                .frame(width: 10, height: 6)
                            Text("소진 공백")
                        }
                    }
                    Spacer()
                }
                .font(.system(size: 9.5))
                .foregroundStyle(theme.mutedForeground)
            } else {
                Text("선택한 구간(\(selectedWindow.label))의 유효한 한도 측정값이 없어 예측 곡선을 표시할 수 없습니다.")
                    .font(.system(size: 11))
                    .foregroundStyle(theme.mutedForeground)
                    .frame(maxWidth: .infinity, alignment: .center)
                    .padding(.vertical, 16)
            }
        }
        .padding(.horizontal, 12)
        .padding(.vertical, 10)
        .background(theme.muted.opacity(theme.isDark ? 0.38 : 0.5))
    }

    private func predictionLineColor(_ status: ForecastStatus) -> Color {
        switch status {
        case .danger, .exhausted: theme.destructive
        case .warning: theme.warning
        case .comfortable, .idle: theme.success
        }
    }

    private func legendSwatch(color: Color, dashed: Bool, label: String) -> some View {
        HStack(spacing: 4) {
            Path { path in
                path.move(to: CGPoint(x: 0, y: 3))
                path.addLine(to: CGPoint(x: 12, y: 3))
            }
            .stroke(
                color,
                style: StrokeStyle(lineWidth: 1.75, lineCap: .round, dash: dashed ? [3, 2.5] : [])
            )
            .frame(width: 12, height: 6)
            Text(label)
        }
    }
}

struct BurnChartView: View {
    let forecast: BurnForecast
    let brand: ServiceBrand
    let theme: ShadcnTheme

    private var calendar: Calendar { .current }

    private func predictionColor() -> Color {
        switch forecast.status {
        case .danger, .exhausted: theme.destructive
        case .warning: theme.warning
        case .comfortable, .idle: theme.success
        }
    }

    private func axisLabel(_ date: Date) -> String {
        switch forecast.window {
        case .fiveHour:
            return BurnForecast.formatHHmm(date, calendar: calendar)
        case .weekly:
            return BurnForecast.formatMonthDay(date, calendar: calendar)
        }
    }

    var body: some View {
        Canvas { context, size in
            guard let windowStart = forecast.windowStart,
                  let resetAt = forecast.resetAt,
                  resetAt > windowStart else { return }

            let padLeft: CGFloat = 34
            let padRight: CGFloat = 10
            let padTop: CGFloat = 8
            let padBottom: CGFloat = 20
            let plotW = max(1, size.width - padLeft - padRight)
            let plotH = max(1, size.height - padTop - padBottom)
            let plotRight = padLeft + plotW
            let plotBottom = padTop + plotH

            let startT = windowStart.timeIntervalSince1970
            let endT = resetAt.timeIntervalSince1970
            let spanT = max(1, endT - startT)

            func xPos(_ epoch: Double) -> CGFloat {
                let ratio = max(0, min(1, (epoch - startT) / spanT))
                return padLeft + CGFloat(ratio) * plotW
            }
            func yPos(_ pct: Double) -> CGFloat {
                let ratio = max(0, min(1, pct / 100.0))
                return plotBottom - CGFloat(ratio) * plotH
            }

            let nowEpoch = forecast.now.timeIntervalSince1970
            let nowX = xPos(nowEpoch)
            let currentY = yPos(forecast.remainingPct)
            let brandColor = brand.color(dark: theme.isDark)
            let predColor = predictionColor()

            // 1. Horizontal grid lines + Y-axis labels (100%, 50%, 0%)
            let labelStyle = Font.system(size: 9.5, weight: .regular).monospacedDigit()
            for pct in [100.0, 50.0, 0.0] {
                let y = yPos(pct)
                var grid = Path()
                grid.move(to: CGPoint(x: padLeft, y: y))
                grid.addLine(to: CGPoint(x: plotRight, y: y))
                context.stroke(
                    grid,
                    with: .color(theme.border.opacity(pct == 0 ? 0.9 : 0.6)),
                    lineWidth: pct == 0 ? 1 : 0.75
                )
                let label = Text("\(Int(pct))%")
                    .font(labelStyle)
                    .foregroundStyle(theme.mutedForeground)
                context.draw(
                    context.resolve(label),
                    at: CGPoint(x: padLeft - 5, y: y),
                    anchor: .trailing
                )
            }

            // 2. Vertical subtle "now" guide line
            var nowLine = Path()
            nowLine.move(to: CGPoint(x: nowX, y: padTop))
            nowLine.addLine(to: CGPoint(x: nowX, y: plotBottom))
            context.stroke(
                nowLine,
                with: .color(theme.border.opacity(0.8)),
                style: StrokeStyle(lineWidth: 0.75, dash: [2, 2])
            )

            // 3. Depleted gap shading (when reaching 0% before reset or already exhausted)
            var zeroCrossX: CGFloat? = nil
            if forecast.status == .exhausted {
                zeroCrossX = nowX
            } else if (forecast.status == .danger || forecast.status == .warning),
                      let eta = forecast.etaDate, eta < resetAt {
                zeroCrossX = xPos(eta.timeIntervalSince1970)
            }
            if let zx = zeroCrossX, zx < plotRight {
                let gapRect = CGRect(x: zx, y: padTop, width: plotRight - zx, height: plotH)
                context.fill(
                    Path(gapRect),
                    with: .color(theme.destructive.opacity(theme.isDark ? 0.14 : 0.08))
                )
                var floorLine = Path()
                floorLine.move(to: CGPoint(x: zx, y: plotBottom))
                floorLine.addLine(to: CGPoint(x: plotRight, y: plotBottom))
                context.stroke(
                    floorLine,
                    with: .color(theme.destructive.opacity(0.65)),
                    lineWidth: 1.5
                )
            }

            // 4. Ideal pace diagonal: (windowStart, 100%) -> (resetAt, 0%)
            var idealPath = Path()
            idealPath.move(to: CGPoint(x: padLeft, y: yPos(100)))
            idealPath.addLine(to: CGPoint(x: plotRight, y: yPos(0)))
            context.stroke(
                idealPath,
                with: .color(theme.mutedForeground.opacity(0.45)),
                style: StrokeStyle(lineWidth: 1, dash: [4, 4])
            )

            // 5. Historical actual curve up to now
            let samples = forecast.sanitizedSamples
            if samples.count >= 2 {
                var actualPoints = samples.map { CGPoint(x: xPos($0.at), y: yPos($0.rem)) }
                if let last = samples.last, nowEpoch - last.at > 1.0 {
                    actualPoints.append(CGPoint(x: nowX, y: currentY))
                }
                var linePath = Path()
                linePath.move(to: actualPoints[0])
                for pt in actualPoints.dropFirst() {
                    linePath.addLine(to: pt)
                }
                // Subtle area fill under actual curve
                var areaPath = linePath
                if let lastPt = actualPoints.last, let firstPt = actualPoints.first {
                    areaPath.addLine(to: CGPoint(x: lastPt.x, y: plotBottom))
                    areaPath.addLine(to: CGPoint(x: firstPt.x, y: plotBottom))
                    areaPath.closeSubpath()
                    context.fill(areaPath, with: .color(brandColor.opacity(theme.isDark ? 0.14 : 0.09)))
                }
                context.stroke(
                    linePath,
                    with: .color(brandColor),
                    style: StrokeStyle(lineWidth: 2, lineCap: .round, lineJoin: .round)
                )
            } else {
                // Single-snapshot initial state: connect (windowStart, 100%) -> (now, currentRem) cleanly
                var initialPath = Path()
                initialPath.move(to: CGPoint(x: padLeft, y: yPos(100)))
                initialPath.addLine(to: CGPoint(x: nowX, y: currentY))
                context.stroke(
                    initialPath,
                    with: .color(brandColor.opacity(0.8)),
                    style: StrokeStyle(lineWidth: 1.75, lineCap: .round, dash: [3, 2.5])
                )
            }

            // 6. Predicted dashed curve from now to 0% crossing or resetAt
            if forecast.status != .exhausted {
                var predPath = Path()
                predPath.move(to: CGPoint(x: nowX, y: currentY))
                let endPt: CGPoint
                if let zx = zeroCrossX {
                    endPt = CGPoint(x: zx, y: plotBottom)
                } else {
                    let endPct = forecast.projectedAtResetPct ?? forecast.remainingPct
                    endPt = CGPoint(x: plotRight, y: yPos(endPct))
                }
                predPath.addLine(to: endPt)
                context.stroke(
                    predPath,
                    with: .color(predColor),
                    style: StrokeStyle(lineWidth: 1.75, lineCap: .round, dash: [5, 3])
                )

                // Highlight 0% crossing point or projected end dot
                if let zx = zeroCrossX {
                    let crossRect = CGRect(x: zx - 4, y: plotBottom - 4, width: 8, height: 8)
                    context.fill(Path(ellipseIn: crossRect), with: .color(theme.card))
                    let innerRect = CGRect(x: zx - 2.75, y: plotBottom - 2.75, width: 5.5, height: 5.5)
                    context.fill(Path(ellipseIn: innerRect), with: .color(predColor))
                } else {
                    let endRect = CGRect(x: endPt.x - 2.5, y: endPt.y - 2.5, width: 5, height: 5)
                    context.fill(Path(ellipseIn: endRect), with: .color(predColor))
                }
            }

            // 7. Current point dot (drawn on top)
            let haloRect = CGRect(x: nowX - 4.5, y: currentY - 4.5, width: 9, height: 9)
            context.fill(Path(ellipseIn: haloRect), with: .color(theme.card))
            let dotRect = CGRect(x: nowX - 3, y: currentY - 3, width: 6, height: 6)
            context.fill(
                Path(ellipseIn: dotRect),
                with: .color(forecast.status == .exhausted ? theme.destructive : brandColor)
            )

            // 8. X-axis labels: 구간 시작 · 지금 · 초기화
            let axisY = plotBottom + 10
            let startText = Text("시작 " + axisLabel(windowStart))
                .font(labelStyle)
                .foregroundStyle(theme.mutedForeground)
            context.draw(
                context.resolve(startText),
                at: CGPoint(x: padLeft, y: axisY),
                anchor: .leading
            )

            let resetText = Text("초기화 " + axisLabel(resetAt))
                .font(labelStyle)
                .foregroundStyle(theme.mutedForeground)
            context.draw(
                context.resolve(resetText),
                at: CGPoint(x: plotRight, y: axisY),
                anchor: .trailing
            )

            // Draw "지금" only when it won't collide with start or reset labels
            if nowX - padLeft > 58 && plotRight - nowX > 66 {
                let nowText = Text("지금")
                    .font(Font.system(size: 9.5, weight: .semibold))
                    .foregroundStyle(theme.foreground)
                context.draw(
                    context.resolve(nowText),
                    at: CGPoint(x: nowX, y: axisY),
                    anchor: .center
                )
            }
        }
    }
}
