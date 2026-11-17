import SwiftUI

struct WeekView: View {
    @Environment(AppStore.self) private var store

    var body: some View {
        NavigationStack {
            ScrollView {
                VStack(alignment: .leading, spacing: 16) {
                    if let w = store.week, w.ready {
                        Text(w.headline ?? "").font(.system(size: 30, weight: .medium)).foregroundStyle(Theme.ink)
                        Card {
                            HStack(alignment: .bottom, spacing: 10) {
                                ForEach(w.days ?? []) { d in
                                    VStack(spacing: 6) {
                                        if d.known, let score = d.sun_score {
                                            Capsule()
                                                .fill(d.big_laundry_day == true ? Theme.sun : Theme.sun.opacity(0.45))
                                                .frame(width: 26, height: CGFloat(18 + score * 22))
                                        } else {
                                            Capsule().fill(Theme.line).frame(width: 26, height: 18)
                                        }
                                        Text(d.weekday).font(.system(size: 13, weight: d.big_laundry_day == true ? .bold : .regular))
                                    }
                                    .frame(maxWidth: .infinity)
                                }
                            }
                            .frame(height: 160, alignment: .bottom)
                        }
                        ForEach((w.days ?? []).filter { $0.known }) { d in
                            HStack {
                                Text(d.weekday).font(.system(size: 16, weight: .semibold)).frame(width: 44, alignment: .leading)
                                Image(systemName: (d.sun_score ?? 0) >= 4 ? "sun.max.fill" : (d.sun_score ?? 0) >= 2
                                      ? "cloud.sun.fill" : "cloud.fill")
                                    .symbolRenderingMode(.multicolor)
                                Spacer()
                                if let b = d.best_window { Text("beste Zeit \(b)").foregroundStyle(Theme.muted) }
                            }
                            .padding(.horizontal, 4)
                        }
                        Text("Tage ohne Vorhersage bleiben grau.").font(.system(size: 13)).foregroundStyle(Theme.muted)
                    } else {
                        ContentUnavailableView("Noch keine Woche", systemImage: "calendar",
                                               description: Text("Starte einen Tag im Demo-Menü."))
                    }
                }
                .padding(Theme.pad)
            }
            .background(Theme.bg)
            .navigationTitle("Woche")
            .task(id: store.frame.scenario) { await store.loadWeek() }
            .refreshable { await store.loadWeek() }
        }
    }
}
