import SwiftUI

struct TodayView: View {
    @Environment(AppStore.self) private var store
    private var phase: String { store.today?.phase ?? store.frame.phase ?? "morning" }

    var body: some View {
        LivingScreen(phase: phase) {
            if store.frame.isRunning, let today = store.today, today.ready {
                ScreenHeading(eyebrow: eyebrow, title: today.headline ?? tr("Dein Tag", "Your day"),
                              subtitle: phase == "morning" ? nil : today.sublines?.first)
                if phase != "evening" && phase != "night", let timeline = today.timeline {
                    TimelineBar(timeline: timeline, now: today.now ?? store.frame.hhmm)
                }
                if phase == "morning" {
                    Text(tr("Bevor du gehst", "Before you leave")).font(Theme.font(14, .semibold)).foregroundStyle(Theme.muted)
                }
                if store.planApproved && phase == "morning" {
                    Label(tr("Alles bereit. Wir kümmern uns um den Rest.", "All set. We’ll take care of the rest."), systemImage: "checkmark.circle.fill")
                        .font(Theme.font(16, .medium)).foregroundStyle(Theme.green).padding(18)
                        .frame(maxWidth: .infinity, alignment: .leading)
                        .background(Theme.greenLight, in: RoundedRectangle(cornerRadius: 20))
                    Button(tr("Plan ansehen", "View plan")) { store.planApproved = false }.font(Theme.font(14, .medium))
                } else {
                    ForEach(today.items ?? []) { item in
                        PlanItemRow(item: item, morning: phase == "morning")
                    }
                }
                if phase != "morning" {
                    // the sunny and pricey hours are said once: by the timeline by day, by the headline in the evening
                    if let savings = today.savings {
                        HStack {
                            Text(tr("Heute bisher gespart", "Saved so far today")).font(Theme.font(15)).foregroundStyle(Theme.muted)
                            Spacer()
                            Text(savings.so_far_text).font(Theme.font(22, .medium)).foregroundStyle(Theme.green).monospacedDigit()
                        }.padding(.top, 2)
                    }
                } else if !store.planApproved {
                    Button {
                        Task { await store.approvePlan() }
                    } label: {
                        if !store.markingItems.isEmpty { ProgressView().tint(.white) }
                        else { Text(tr("Klingt gut", "Sounds good") + (today.savings.map { " · " + tr("spart ", "save ") + $0.expected_text } ?? "")) }
                    }.buttonStyle(PrimaryButtonStyle()).disabled(!store.markingItems.isEmpty)
                    .accessibilityIdentifier("approvePlan")
                }
                if let error = store.actionError { InlineError(message: error) }
                if !store.connected {
                    InlineError(message: tr("Verbindung unterbrochen. Die letzten Daten bleiben sichtbar.", "Connection lost. Showing the last update."), retry: store.reconnect)
                }
                if let story = store.stories.first {
                    DisclosureGroup(tr("Warum dieser Plan?", "Why this plan?")) {
                        Text(story.sentence).font(Theme.font(14)).foregroundStyle(Theme.muted).padding(.top, 8)
                    }.font(Theme.font(13, .medium)).tint(Theme.muted).padding(.top, 6)
                }
            } else if store.frame.isRunning && store.lastError == nil {
                ScreenHeading(eyebrow: tr("Heute", "Today"), title: tr("Dein Plan wird vorbereitet", "Getting your day ready"))
                ProgressView().frame(maxWidth: .infinity).padding(30)
            } else {
                EmptyDayView()
            }
        }
        .task { await store.loadToday() }
        .refreshable { await store.loadToday() }
    }

    private var eyebrow: String {
        if phase == "morning" {
            let day = String((store.frame.t ?? "").prefix(10))
            let f = DateFormatter(); f.dateFormat = "yyyy-MM-dd"
            let text = f.date(from: day)?.formatted(.dateTime.weekday(.abbreviated).month(.abbreviated).day()) ?? ""
            return tr("Guten Morgen", "Good morning") + " · " + text
        }
        return (phase == "evening" || phase == "night" ? tr("Abends", "Evening") : tr("Jetzt", "Now")) + " · " + store.frame.hhmm
    }
}

struct PlanItemRow: View {
    @Environment(AppStore.self) private var store
    @Environment(\.dynamicTypeSize) private var typeSize
    let item: TodayItem
    let morning: Bool
    @State private var expanded = false

    private var checked: Bool { store.completedItems.contains(item.id) }
    private var isTask: Bool { item.kind != "info" }
    private var label: String {
        ["washer", "dryer", "dishwasher", "car"].contains(item.icon) ? localizedMachine(item.icon) : item.title
    }
    private var detail: String {
        if checked { return tr("Erledigt", "Done") }
        if let machine = store.frame.machines?.first(where: { $0.name.lowercased() == item.icon }), machine.running {
            return tr("Fertig ", "Done ") + (machine.done_at ?? item.time)
        }
        if item.kind == "info" { return item.subtitle }
        return item.instruction
    }
    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            HStack(spacing: 12) {
                DesignIcon(name: Theme.asset(item.icon)).frame(width: 36, height: 36)
                    .background(.white, in: RoundedRectangle(cornerRadius: 12))
                VStack(alignment: .leading, spacing: 4) {
                    Text(label).font(Theme.font(16, .medium)).foregroundStyle(Theme.ink)
                    if typeSize.isAccessibilitySize { Text(detail).font(Theme.font(14)).foregroundStyle(Theme.muted) }
                }
                Spacer(minLength: 4)
                if !typeSize.isAccessibilitySize {
                    Text(detail).font(Theme.font(14)).foregroundStyle(checked || !morning ? Theme.green : Theme.muted)
                        .multilineTextAlignment(.trailing).fixedSize(horizontal: false, vertical: true)
                }
                if morning && isTask {
                    Button { Task { await store.mark(item, "done") } } label: {
                        Group {
                            if store.markingItems.contains(item.id) { ProgressView() }
                            else { Image(systemName: checked ? "checkmark" : "").font(.system(size: 14, weight: .bold)) }
                        }.frame(width: 26, height: 26).foregroundStyle(.white)
                            .background(checked ? Theme.green : .white, in: RoundedRectangle(cornerRadius: 8))
                            .overlay(RoundedRectangle(cornerRadius: 8).stroke(checked ? Theme.green : Theme.line, lineWidth: 2))
                            .frame(width: 32, height: 44)
                    }.disabled(checked || store.markingItems.contains(item.id))
                        .accessibilityLabel(tr("Als erledigt markieren: ", "Mark done: ") + label)
                }
            }.padding(.vertical, 7).frame(minHeight: 50)
            if !morning && item.kind == "manual_task" && !checked {
                Button { Task { await store.mark(item, "remind") } } label: {
                    Text(store.remindedItems.contains(item.id) ? tr("Erinnerung gesetzt", "Reminder set") : tr("Erinnere mich ", "Remind me ") + item.hhmm)
                        .font(Theme.font(14, .semibold)).foregroundStyle(.white).padding(.horizontal, 14).padding(.vertical, 8)
                        .background(Theme.green, in: Capsule())
                }.disabled(store.remindedItems.contains(item.id) || store.markingItems.contains(item.id))
                    .frame(maxWidth: .infinity, alignment: .trailing).padding(.bottom, 7)
            }
            Rectangle().fill(Theme.line).frame(height: 1)
        }
        .padding(.horizontal, store.highlightItem == item.id ? 8 : 0)
        .background(store.highlightItem == item.id ? Theme.greenLight : .clear, in: RoundedRectangle(cornerRadius: 12))
    }
}

struct TimelineBar: View {
    let timeline: Today.Timeline
    let now: String
    private var segments: [Today.Segment] { timeline.segments.filter { $0.kind == "sunny" || $0.kind == "pricey" || $0.kind == "expensive" } }
    var body: some View {
        VStack(spacing: 8) {
            GeometryReader { geo in
                let position = TimelineGeometry.position(now, from: timeline.from, to: timeline.to)
                ZStack(alignment: .topLeading) {
                    Capsule().fill(Color(hex: 0xE6E7E1)).frame(height: 8).offset(y: 22)
                    ForEach(segments, id: \.self) { s in
                        if let interval = TimelineGeometry.interval(start: s.start, end: s.end, from: timeline.from, to: timeline.to) {
                            Capsule().fill(s.kind == "sunny" ? Theme.sun : Theme.terraSegment)
                                .frame(width: max(2, geo.size.width * (interval.upperBound-interval.lowerBound)), height: 8)
                                .offset(x: geo.size.width * interval.lowerBound, y: 22)
                        }
                    }
                    VStack(spacing: 5) {
                        Text(tr("Jetzt", "Now")).font(Theme.font(11, .semibold)).foregroundStyle(Theme.ink)
                        Circle().fill(Theme.ink).frame(width: 16, height: 16).overlay(Circle().stroke(.white, lineWidth: 3)).shadow(color: .black.opacity(0.2), radius: 2, y: 2)
                    }.position(x: min(geo.size.width-18, max(18, geo.size.width * position)), y: 17)
                }
            }.frame(height: 33)
            HStack(alignment: .top, spacing: 16) {
                ForEach(segments.prefix(2), id: \.self) { s in
                    VStack(alignment: .leading, spacing: 2) {
                        Text(s.kind == "sunny" ? tr("Sonnig & günstig", "Sunny & cheap") : tr("Teuer", "Pricey"))
                            .font(Theme.font(12, .semibold)).foregroundStyle(s.kind == "sunny" ? Color(hex: 0x9E7314) : Theme.terra)
                        Text(s.start + " – " + s.end).font(Theme.font(12)).foregroundStyle(Theme.muted)
                    }.frame(maxWidth: .infinity, alignment: .leading)
                }
            }.padding(.leading,  min(112, 50))
        }.padding(.bottom, 6).accessibilityElement(children: .combine)
    }
}

struct EmptyDayView: View {
    @Environment(AppStore.self) private var store
    var body: some View {
        ScreenHeading(eyebrow: "SmartE", title: tr("Nutze deinen Sonnenschein.", "Use your own sunshine."), subtitle: tr("Starte einen Demo-Tag und sieh, wie dein Haus Energie spart.", "Start a demo day and watch your house save energy."))
        ForEach(store.scenarios) { scenario in
            Button { Task { await store.startDay(scenario.id) } } label: {
                VStack(spacing: 3) {
                    Text(scenario.title)
                    Text(scenario.subtitle).font(Theme.font(13)).opacity(0.85)
                }
            }.buttonStyle(PrimaryButtonStyle()).disabled(store.busy)
        }
        if store.busy { ProgressView().frame(maxWidth: .infinity) }
        if !store.connected {
            InlineError(message: tr("Verbinde dich mit dem Demo-Haus, um deinen Plan zu sehen.", "Connect to the demo house to see your plan."), retry: store.reconnect)
            Button(tr("Verbindung einrichten", "Connection settings")) { store.showDemo = true }.font(Theme.font(15, .medium))
        }
    }
}
