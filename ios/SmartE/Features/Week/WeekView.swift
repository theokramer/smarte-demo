import SwiftUI

struct WeekView: View {
    @Environment(AppStore.self) private var store
    @State private var selected: String?
    @State private var reminded: String?
    @State private var error: String?
    @State private var scheduling = false
    private var days: [Week.Day] { store.week?.days ?? [] }
    private var best: Week.Day? { days.first { $0.big_laundry_day == true } ?? days.filter(\.known).max { ($0.sun_score ?? 0) < ($1.sun_score ?? 0) } }
    private var chosen: Week.Day? { days.first { $0.id == selected } ?? best }
    var body: some View {
        LivingScreen(phase: "day", caption: best.map { $0.weekday + tr(" · sonnigster Tag", " · sunniest day") }) {
            if let week = store.week, week.ready {
                ScreenHeading(eyebrow: tr("Diese Woche", "This week"), title: week.headline ?? tr("Deine Sonnenwoche", "Your week of sunshine"), subtitle: tr("Plane große Maschinen für die sonnigen Stunden.", "Plan big machines for the sunniest hours."))
                HStack(alignment: .top, spacing: 4) {
                    ForEach(days) { day in
                        Button { if day.known { selected = day.id } } label: {
                            VStack(spacing: 8) {
                                DesignIcon(name: (day.sun_score ?? 0) >= 4 ? "88-324-imgFrame3" : (day.sun_score ?? 0) >= 2 ? "88-324-imgFrame4" : "88-324-imgFrame5")
                                ZStack(alignment: .bottom) {
                                    Capsule().fill(Theme.line)
                                    Capsule().fill(day.id == best?.id ? Theme.sun : Color(hex: 0xEDCC80))
                                        .frame(height: day.known ? CGFloat(min(5, max(0, day.sun_score ?? 0))) * 14 : 0)
                                }.frame(width: 10, height: 70)
                                Text(day.weekday).font(Theme.font(12, day.id == chosen?.id ? .semibold : .regular))
                                    .foregroundStyle(day.id == chosen?.id ? Theme.ink : Theme.muted).lineLimit(1).minimumScaleFactor(0.75)
                            }.padding(.vertical, 10).frame(maxWidth: .infinity)
                                .background(day.id == chosen?.id ? Theme.sunLight : .clear, in: RoundedRectangle(cornerRadius: 16))
                                .overlay(RoundedRectangle(cornerRadius: 16).stroke(day.id == chosen?.id ? Theme.sun : .clear))
                        }.buttonStyle(.plain).disabled(!day.known)
                            .accessibilityLabel(day.weekday + ", " + (day.best_window ?? tr("Noch keine Vorhersage", "Forecast not available")))
                            .accessibilityAddTraits(day.id == chosen?.id ? .isSelected : [])
                    }
                }
                if let day = chosen {
                    if selected != nil, let window = day.best_window {
                        Text(tr("Beste Zeit: ", "Best time: ") + window).font(Theme.font(15)).foregroundStyle(Theme.muted)
                    }
                    Button { Task { await remind(day) } } label: {
                        Text(reminded == day.id ? tr("Erinnerung gesetzt", "Reminder set") : tr("Erinnere mich ", "Remind me ") + day.weekday + tr(" früh", " morning"))
                    }.buttonStyle(PrimaryButtonStyle()).disabled(scheduling || reminded == day.id)
                }
                if let error { InlineError(message: error) }
                if days.contains(where: { !$0.known }) {
                    Text(tr("Graue Tage haben noch keine Vorhersage.", "Grey days don’t have a forecast yet.")).font(Theme.font(13)).foregroundStyle(Theme.muted)
                }
            } else {
                ScreenHeading(eyebrow: tr("Diese Woche", "This week"), title: tr("Deine Woche beginnt hier", "Your week starts here"), subtitle: tr("Starte einen Tag, um die Sonnenvorhersage zu sehen.", "Start a day to see your sunshine forecast."))
                Button(tr("Demo öffnen", "Open demo")) { store.showDemo = true }.buttonStyle(PrimaryButtonStyle())
                if store.lastError != nil { InlineError(message: tr("Die Vorhersage konnte nicht geladen werden.", "Couldn’t load the forecast.")) { Task { await store.loadWeek() } } }
            }
        }.task(id: store.frame.scenario) { selected = nil; reminded = nil; await store.loadWeek() }
            .refreshable { await store.loadWeek() }
    }
    private func remind(_ day: Week.Day) async {
        scheduling = true; defer { scheduling = false }
        let formatter = DateFormatter(); formatter.dateFormat = "yyyy-MM-dd"
        let weekday = formatter.date(from: day.date).map { Calendar.current.component(.weekday, from: $0) }
        do {
            try await Reminders.schedule(id: "week-" + day.date, title: "SmartE", body: tr("Ein guter Tag für die Wäsche. ", "A good day for laundry. ") + (day.best_window ?? ""), date: Reminders.nextTime(store.preferences.morning, weekday: weekday), link: "smarte://week")
            reminded = day.id; error = nil
        } catch { self.error = error.localizedDescription }
    }
}
