import SwiftUI

struct SavingsView: View {
    @Environment(AppStore.self) private var store
    private var currency: String { store.frame.currency == "$" ? "USD" : "EUR" }
    // Only measured savings become labels; the Figma's example amounts are never fabricated.
    private var labels: [String] { (store.savings?.days ?? []).filter { $0.saved > 0 }.suffix(3).map { "+" + $0.saved.formatted(.currency(code: currency)) } }
    var body: some View {
        LivingScreen(phase: "day", savings: labels) {
            if let savings = store.savings, savings.ready {
                VStack(alignment: .leading, spacing: 2) {
                    Text(tr("In dieser Demo gespart", "Saved in this demo")).font(Theme.font(14, .medium)).foregroundStyle(Theme.muted)
                    Text(savings.total_text ?? "–").font(Theme.font(48, .medium)).foregroundStyle(Theme.green).monospacedDigit()
                }
                if let share = savings.sunshine_used_share {
                    Card {
                        VStack(alignment: .leading, spacing: 10) {
                            HStack {
                                Text(tr("Sonne zuhause genutzt", "Sunshine used at home")).foregroundStyle(Theme.ink)
                                Spacer(minLength: 4)
                                Text(tr("\(share) von 10", "\(share) of 10")).foregroundStyle(Theme.green)
                            }.font(Theme.font(15, .semibold))
                            HStack(spacing: 0) {
                                ForEach(0..<10, id: \.self) { index in
                                    DesignIcon(name: index < share ? "88-467-imgFrame3" : "88-467-imgFrame4", size: 24)
                                        .frame(maxWidth: .infinity)
                                }
                            }.accessibilityHidden(true)
                            Text(tr("Dein eigener Strom bleibt im Haus.", "More of your sunshine stays at home.")).font(Theme.font(13)).foregroundStyle(Theme.muted)
                        }
                    }
                }
                if let win = savings.biggest_win {
                    Card(fill: Theme.greenLight) {
                        HStack(spacing: 12) {
                            DesignIcon(name: "88-467-imgFrame5", size: 22)
                            Text(tr("Größter Tagesgewinn: ", "Biggest daily win: ") + win.saved.formatted(.currency(code: currency)))
                                .font(Theme.font(14)).foregroundStyle(Theme.ink)
                        }
                    }
                }
                if let finished = savings.finished_days, !finished.isEmpty {
                    DisclosureGroup(tr("Abgeschlossene Tage", "Completed days")) {
                        ForEach(finished.reversed()) { day in
                            HStack {
                                Text(day.date)
                                Spacer()
                                Text(day.saved, format: .currency(code: currency)).foregroundStyle(Theme.green)
                            }.font(Theme.font(14)).padding(.vertical, 8)
                        }
                    }.font(Theme.font(14, .medium)).padding(.top, 8)
                }
            } else {
                ScreenHeading(eyebrow: tr("Ersparnis", "Savings"), title: tr("Kleine Änderungen lohnen sich", "Small changes add up"), subtitle: tr("Deine Ersparnis erscheint, sobald ein Demo-Tag läuft.", "Your savings appear once a demo day is running."))
                Button(tr("Demo öffnen", "Open demo")) { store.showDemo = true }.buttonStyle(PrimaryButtonStyle())
                if store.lastError != nil { InlineError(message: tr("Die Ersparnis konnte nicht geladen werden.", "Couldn’t load savings.")) { Task { await store.loadSavings() } } }
            }
        }.task(id: store.frame.hhmm.prefix(2)) { await store.loadSavings() }
            .refreshable { await store.loadSavings() }
    }
}
