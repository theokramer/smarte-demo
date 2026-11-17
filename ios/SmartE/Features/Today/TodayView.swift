import SwiftUI

struct TodayView: View {
    @Environment(AppStore.self) private var store
    @State private var approved = false

    var body: some View {
        let frame = store.frame
        let today = store.today
        ZStack(alignment: .top) {
            Theme.bg.ignoresSafeArea()
            if frame.isRunning {
                ScrollView {
                    VStack(spacing: 0) {
                        HouseHero(frame: frame, phase: today?.phase ?? frame.phase)
                            .frame(height: 420)
                        panel(today, frame)
                            .background(Theme.bg, in: UnevenRoundedRectangle(topLeadingRadius: 32, topTrailingRadius: 32))
                            .offset(y: -32)
                    }
                }
                .ignoresSafeArea(edges: .top)
                .scrollIndicators(.hidden)
            } else {
                EmptyDayView()
            }
            topBar(frame)
        }
    }

    // MARK: - top bar: clock + demo button

    private func topBar(_ f: LiveFrame) -> some View {
        HStack {
            if f.isRunning {
                Text(f.clock ?? "")
                    .font(.system(size: 15, weight: .semibold).monospacedDigit())
                    .padding(.horizontal, 12).padding(.vertical, 6)
                    .background(.white.opacity(0.9), in: Capsule())
            }
            Spacer()
            Button { store.showDemo = true } label: {
                Label("Demo", systemImage: store.connected ? "play.circle.fill" : "wifi.slash")
                    .font(.system(size: 15, weight: .semibold))
                    .padding(.horizontal, 12).padding(.vertical, 6)
                    .background(.white.opacity(0.9), in: Capsule())
            }
            .tint(store.connected ? Theme.green : Theme.terra)
            .accessibilityLabel(Text("Demo-Steuerung"))
        }
        .padding(.horizontal, Theme.pad)
        .padding(.top, 4)
    }

    // MARK: - the panel over the hero

    @ViewBuilder
    private func panel(_ t: Today?, _ f: LiveFrame) -> some View {
        VStack(alignment: .leading, spacing: 18) {
            VStack(alignment: .leading, spacing: 6) {
                Text(t?.headline ?? " ")
                    .font(.system(size: 30, weight: .medium))
                    .foregroundStyle(Theme.ink)
                    .lineSpacing(2)
                ForEach(t?.sublines ?? [], id: \.self) { s in
                    Text(s).font(.system(size: 16)).foregroundStyle(Theme.muted)
                }
            }
            .padding(.top, 26)

            if let tl = t?.timeline { TimelineBar(timeline: tl, now: t?.now ?? f.hhmm) }

            if let story = store.stories.first {
                Card(fill: Theme.sunLight.opacity(0.7)) {
                    VStack(alignment: .leading, spacing: 4) {
                        Text("Warum? · \(story.hhmm)").font(.system(size: 12, weight: .semibold)).foregroundStyle(Theme.muted)
                        Text(story.sentence).font(.system(size: 16, weight: .medium)).foregroundStyle(Theme.ink)
                    }
                }
                .id(story.id)
                .transition(.move(edge: .top).combined(with: .opacity))
            }

            let items = t?.items ?? []
            if !items.isEmpty {
                Text("Dein Plan").font(.system(size: 13, weight: .semibold)).foregroundStyle(Theme.muted)
                    .textCase(.uppercase)
                VStack(spacing: 10) {
                    ForEach(items) { item in
                        ItemRow(item: item, currency: t?.currency, highlighted: store.highlightItem == item.id)
                    }
                }
            }
            ForEach(t?.info ?? []) { item in ItemRow(item: item, currency: t?.currency, highlighted: false) }

            if let s = t?.savings {
                HStack {
                    VStack(alignment: .leading, spacing: 2) {
                        Text("Heute gespart").font(.system(size: 13)).foregroundStyle(Theme.muted)
                        Text(s.so_far_text).font(.system(size: 28, weight: .semibold).monospacedDigit())
                            .foregroundStyle(Theme.green)
                            .contentTransition(.numericText())
                    }
                    Spacer()
                    Image(systemName: "leaf.fill").font(.system(size: 28)).foregroundStyle(Theme.greenLight)
                }
                .padding(18)
                .background(Theme.card, in: RoundedRectangle(cornerRadius: 22, style: .continuous))
                if (t?.phase == "morning") && s.expected >= 0.05 && !items.filter({ $0.kind == "manual_task" }).isEmpty {
                    Button {
                        approved = true
                        Task { for i in items where i.kind == "manual_task" { await store.mark(i, "done") } }
                    } label: {
                        Text(approved ? String(localized: "Gemacht ✓") : String(localized: "Klingt gut · spart \(s.expected_text)"))
                    }
                    .buttonStyle(PrimaryButtonStyle())
                    .disabled(approved)
                }
            }
            Spacer(minLength: 110)                       // clear of the floating tab bar
        }
        .padding(.horizontal, Theme.pad)
        .animation(.easeInOut, value: store.stories.first?.id)
    }
}

struct ItemRow: View {
    let item: TodayItem
    var currency: String?
    let highlighted: Bool

    private var code: String { currency == "$" ? "USD" : "EUR" }

    var body: some View {
        HStack(alignment: .top, spacing: 14) {
            Image(systemName: Theme.symbol(item.icon))
                .font(.system(size: 20))
                .foregroundStyle(item.kind == "info" ? Theme.muted : Theme.green)
                .frame(width: 40, height: 40)
                .background(item.kind == "info" ? Theme.bg : Theme.greenLight, in: Circle())
            VStack(alignment: .leading, spacing: 3) {
                Text(item.title).font(.system(size: 16, weight: .semibold)).foregroundStyle(Theme.ink)
                Text(item.subtitle).font(.system(size: 14)).foregroundStyle(Theme.muted)
                if item.saves >= 0.01 {
                    Text("spart \(item.saves, format: .currency(code: code))")
                        .font(.system(size: 13, weight: .semibold)).foregroundStyle(Theme.green)
                }
            }
            Spacer(minLength: 0)
        }
        .padding(14)
        .background(Theme.card, in: RoundedRectangle(cornerRadius: 20, style: .continuous))
        .overlay(RoundedRectangle(cornerRadius: 20).stroke(highlighted ? Theme.green : .clear, lineWidth: 2))
    }
}

/// Now → the next hours: sunny & cheap stretches and pricey ones (docs/SPEC.md §9).
struct TimelineBar: View {
    let timeline: Today.Timeline
    let now: String

    private func minutes(_ s: String) -> Double {
        let p = s.split(separator: ":").compactMap { Double($0) }
        return p.count == 2 ? p[0] * 60 + p[1] : 0
    }

    /// Where a segment sits on the bar (it may run past midnight).
    private func place(_ seg: Today.Segment, start: Double, span: Double, width: CGFloat) -> (x: CGFloat, width: CGFloat) {
        var a = minutes(seg.start), b = minutes(seg.end)
        if a < start { a += 24 * 60 }
        if b <= a { b += 24 * 60 }
        let x0 = max(0, (a - start) / span) * width, x1 = min(1, (b - start) / span) * width
        return (x0, max(6, x1 - x0))
    }

    var body: some View {
        let start = minutes(timeline.from)
        var end = minutes(timeline.to)
        if end <= start { end += 24 * 60 }
        let span = end - start
        return VStack(alignment: .leading, spacing: 6) {
            GeometryReader { geo in
                let w = geo.size.width
                ZStack(alignment: .leading) {
                    Capsule().fill(Theme.line).frame(height: 12)
                    ForEach(timeline.segments, id: \.self) { seg in
                        let r = place(seg, start: start, span: span, width: w)
                        Capsule()
                            .fill(seg.kind == "sunny" ? Theme.sun : Theme.terraSegment)
                            .frame(width: r.width, height: 12)
                            .offset(x: r.x)
                    }
                    Circle().fill(Theme.ink).frame(width: 16, height: 16).overlay(Circle().stroke(.white, lineWidth: 3))
                }
            }
            .frame(height: 16)
            HStack {
                Text("Jetzt").font(.system(size: 12, weight: .semibold))
                Spacer()
                ForEach(timeline.segments.prefix(2), id: \.self) { seg in
                    Text("\(seg.label) \(seg.start)–\(seg.end)")
                        .font(.system(size: 12))
                        .foregroundStyle(seg.kind == "sunny" ? Theme.ink : Theme.terra)
                }
            }
            .foregroundStyle(Theme.muted)
        }
    }
}

/// No day running yet: the one big action is starting one.
struct EmptyDayView: View {
    @Environment(AppStore.self) private var store

    var body: some View {
        VStack(spacing: 20) {
            Spacer()
            Image(systemName: "house.and.flag").font(.system(size: 64)).foregroundStyle(Theme.sun)
            Text("Starte einen Tag").font(.system(size: 30, weight: .medium))
            Text("Die Welt ist geskriptet, das Haus entscheidet selbst.")
                .font(.system(size: 16)).foregroundStyle(Theme.muted).multilineTextAlignment(.center)
            VStack(spacing: 12) {
                ForEach(store.scenarios) { s in
                    Button { Task { await store.startDay(s.id) } } label: {
                        VStack(alignment: .leading, spacing: 4) {
                            Text(s.title).font(.system(size: 18, weight: .semibold)).foregroundStyle(Theme.ink)
                            Text(s.subtitle).font(.system(size: 14)).foregroundStyle(Theme.muted)
                        }
                        .frame(maxWidth: .infinity, alignment: .leading)
                        .padding(18)
                        .background(Theme.card, in: RoundedRectangle(cornerRadius: 22, style: .continuous))
                    }
                    .disabled(store.busy)
                }
            }
            if !store.connected {
                Text("Keine Verbindung zu \(store.serverURL)").font(.system(size: 13)).foregroundStyle(Theme.terra)
            }
            if let e = store.lastError { Text(e).font(.system(size: 12)).foregroundStyle(Theme.terra) }
            Spacer()
        }
        .padding(Theme.pad)
    }
}
