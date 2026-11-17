import SwiftUI

struct SavingsView: View {
    @Environment(AppStore.self) private var store

    var body: some View {
        NavigationStack {
            ScrollView {
                VStack(alignment: .leading, spacing: 16) {
                    if let s = store.savings, s.ready {
                        Card(fill: Theme.greenLight) {
                            VStack(alignment: .leading, spacing: 4) {
                                Text("Gespart in dieser Demo").font(.system(size: 14)).foregroundStyle(Theme.muted)
                                Text(s.total_text ?? "–").font(.system(size: 44, weight: .semibold).monospacedDigit())
                                    .foregroundStyle(Theme.green)
                                Text("Fair gezählt: was für morgen gespeichert ist, zählt mit.")
                                    .font(.system(size: 13)).foregroundStyle(Theme.muted)
                            }
                        }
                        if let share = s.sunshine_used_share {
                            Card {
                                VStack(alignment: .leading, spacing: 10) {
                                    Text(s.sunshine_used_text ?? "").font(.system(size: 17, weight: .semibold))
                                    HStack(spacing: 6) {
                                        ForEach(0..<10, id: \.self) { i in
                                            Image(systemName: "sun.max.fill")
                                                .foregroundStyle(i < share ? Theme.sun : Theme.line)
                                        }
                                    }
                                    .font(.system(size: 20))
                                }
                            }
                        }
                        if let finished = s.finished_days, !finished.isEmpty {
                            Text("Abgeschlossene Tage").font(.system(size: 13, weight: .semibold)).foregroundStyle(Theme.muted)
                                .textCase(.uppercase)
                            ForEach(finished.reversed()) { d in
                                HStack {
                                    Text(d.scenario == "cloudy" ? String(localized: "Bewölkter Samstag")
                                         : String(localized: "Sonniger Samstag"))
                                    Spacer()
                                    Text(d.saved, format: .currency(code: "EUR")).foregroundStyle(Theme.green)
                                        .monospacedDigit()
                                }
                                .padding(14)
                                .background(Theme.card, in: RoundedRectangle(cornerRadius: 18, style: .continuous))
                            }
                        }
                        if let win = s.biggest_win {
                            Card(fill: Theme.sunLight) {
                                VStack(alignment: .leading, spacing: 4) {
                                    Text("Größter Gewinn").font(.system(size: 13)).foregroundStyle(Theme.muted)
                                    Text(win.saved, format: .currency(code: "EUR")).font(.system(size: 24, weight: .semibold))
                                }
                            }
                        }
                    } else {
                        ContentUnavailableView("Noch nichts gespart", systemImage: "eurosign.circle",
                                               description: Text("Starte einen Tag im Demo-Menü."))
                    }
                }
                .padding(Theme.pad)
            }
            .background(Theme.bg)
            .navigationTitle("Ersparnis")
            .task(id: store.frame.hhmm.prefix(2)) { await store.loadSavings() }
            .refreshable { await store.loadSavings() }
        }
    }
}
