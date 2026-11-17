import SwiftUI

struct SettingsView: View {
    @Environment(AppStore.self) private var store
    @Environment(\.dismiss) private var dismiss
    @State private var editSetup = false
    @State private var saved = false
    var body: some View {
        @Bindable var store = store
        NavigationStack {
            Form {
                Section(tr("Dein Zuhause", "Your home")) {
                    LabeledContent(tr("Adresse", "Address"), value: store.preferences.address)
                    LabeledContent(tr("Solarmodule", "Solar panels"), value: "\(store.preferences.panels)")
                    LabeledContent(tr("Geräte", "Appliances"), value: "\(store.preferences.appliances.count)")
                    Button(tr("Angaben bearbeiten", "Edit home details")) { editSetup = true }
                }
                Section(tr("Mitteilungen", "Notifications")) {
                    Toggle(tr("Morgendlicher Plan", "Morning plan"), isOn: $store.preferences.notifications)
                    if store.preferences.notifications {
                        DatePicker(tr("Jeden Morgen um", "Every morning at"), selection: Binding(get: {
                            let f = DateFormatter(); f.dateFormat = "HH:mm"; return f.date(from: store.preferences.morning) ?? Date()
                        }, set: { date in
                            let f = DateFormatter(); f.dateFormat = "HH:mm"; store.preferences.morning = f.string(from: date)
                        }), displayedComponents: .hourAndMinute)
                    }
                    Button(saved ? tr("Gespeichert", "Saved") : tr("Einstellungen speichern", "Save preferences")) {
                        Task {
                            if store.preferences.notifications {
                                do {
                                    guard try await Reminders.permission() else { store.actionError = Reminders.ReminderError.disabled.localizedDescription; return }
                                    UIApplication.shared.registerForRemoteNotifications()
                                } catch { store.actionError = error.localizedDescription; return }
                            }
                            saved = await store.savePreferences()
                        }
                    }.disabled(store.busy)
                    if let error = store.actionError { Text(error).font(.footnote).foregroundStyle(Theme.terra) }
                }
                Section {
                    Button {
                        dismiss()
                        DispatchQueue.main.asyncAfter(deadline: .now() + 0.35) { store.showDemo = true }
                    } label: { Label(tr("Demo-Steuerung", "Demo controls"), systemImage: "play.circle") }
                    LabeledContent(tr("Verbindung", "Connection"), value: store.connected ? tr("Verbunden", "Connected") : tr("Offline", "Offline"))
                } footer: {
                    Text(tr("Diese App steuert das SmartE-Demo-Haus. Live-Werte folgen dem gewählten Szenario. Persönliche Angaben werden gespeichert; echte Solaranbieter sind noch nicht verbunden.", "This app controls the SmartE demo house. Live values follow the selected scenario. Home preferences are saved; real solar providers are not connected yet."))
                }
            }.scrollContentBackground(.hidden).background(Theme.bg)
                .navigationTitle(tr("Einstellungen", "Settings")).navigationBarTitleDisplayMode(.inline)
                .toolbar { ToolbarItem(placement: .confirmationAction) { Button(tr("Fertig", "Done")) { dismiss() } } }
                .sheet(isPresented: $editSetup) { SetupView(isEditing: true).environment(store) }
        }
    }
}
