import SwiftUI

/// Run the demo from the phone: pick a day and start it, then play / pause, speed, chapters and the world's surprises.
/// Only the world is steered here (sun, people, temperature, time) — the house still decides for itself.
struct DemoPanel: View {
    @Environment(AppStore.self) private var store
    @Environment(\.dismiss) private var dismiss
    @State private var server = ""

    var body: some View {
        let f = store.frame
        NavigationStack {
            List {
                Section {
                    HStack {
                        Circle().fill(store.connected ? Theme.green : Theme.terra).frame(width: 10, height: 10)
                        Text(store.connected ? "Verbunden" : "Nicht verbunden")
                        Spacer()
                        Text(f.board ?? "–").font(.system(size: 13)).foregroundStyle(Theme.muted).lineLimit(1)
                    }
                    if let e = store.lastError {
                        Text(e).font(.system(size: 13)).foregroundStyle(Theme.terra)
                    }
                } header: { Text("Haus & Arduino") }

                Section {
                    ForEach(store.scenarios) { s in
                        Button {
                            Task { if await store.startDay(s.id) { dismiss() } }
                        } label: {
                            HStack {
                                VStack(alignment: .leading, spacing: 3) {
                                    Text(s.title).font(.system(size: 17, weight: .semibold)).foregroundStyle(Theme.ink)
                                    Text(s.subtitle).font(.system(size: 13)).foregroundStyle(Theme.muted)
                                }
                                Spacer()
                                Image(systemName: f.scenario == s.id && f.state == "playing" ? "arrow.clockwise" : "play.fill")
                                    .foregroundStyle(Theme.green)
                            }
                        }
                        .disabled(store.busy)
                    }
                } header: { Text("Tag starten") } footer: {
                    Text("Startet den Tag um 05:30. Das echte Arduino-Haus läuft mit.")
                }

                if f.isRunning {
                    Section {
                        HStack {
                            Text(f.clock ?? "").font(.system(size: 22, weight: .semibold).monospacedDigit())
                            Spacer()
                            Text(stateText(f.state)).foregroundStyle(Theme.muted)
                        }
                        if let c = f.chapter { Text(c.title).foregroundStyle(Theme.muted) }
                        HStack(spacing: 12) {
                            control("backward.end.fill", "prev_chapter")
                            Button {
                                Task { await store.control(f.state == "playing" ? "pause" : "play") }
                            } label: {
                                Image(systemName: f.state == "playing" ? "pause.fill" : "play.fill")
                                    .font(.system(size: 24)).frame(maxWidth: .infinity, minHeight: 44)
                            }
                            .buttonStyle(.borderedProminent).tint(Theme.green)
                            .disabled(f.state == "finished")
                            control("forward.end.fill", "next_chapter")
                        }
                        Picker("Tempo", selection: Binding(
                            get: { f.speed ?? 1 },
                            set: { v in Task { await store.control("speed", v) } })) {
                            Text("×½").tag(0.5); Text("×1").tag(1.0); Text("×2").tag(2.0); Text("×4").tag(4.0)
                        }
                        .pickerStyle(.segmented)
                    } header: { Text("Uhr") }

                    Section {
                        LazyVGrid(columns: [GridItem(.flexible()), GridItem(.flexible())], spacing: 10) {
                            inject("cloud.fill", "Wolke", "cloud")
                            inject("sun.max.fill", "Sonne zurück", "sun")
                            inject("house.fill", "Jemand kommt heim", "someone_home")
                            inject("figure.walk", "Alle gehen", "someone_leaves")
                            inject("thermometer.sun.fill", "Hitzewelle", "heatwave")
                            inject("eurosign.circle.fill", "Preisspitze", "price_spike")
                        }
                        .buttonStyle(.plain)
                    } header: { Text("Die Welt ändern") }

                    if let chapters = f.chapters, !chapters.isEmpty {
                        Section {
                            ForEach(chapters, id: \.self) { c in
                                Button {
                                    Task { await store.control("jump_to", c.at) }
                                } label: {
                                    HStack {
                                        Text(c.at).monospacedDigit().foregroundStyle(Theme.muted)
                                        Text(c.title).foregroundStyle(Theme.ink)
                                        Spacer()
                                        if f.chapter == c { Image(systemName: "dot.radiowaves.left.and.right").foregroundStyle(Theme.green) }
                                    }
                                }
                            }
                        } header: { Text("Kapitel") }
                    }
                }

                Section {
                    TextField("http://localhost:8000", text: $server)
                        .keyboardType(.URL).textInputAutocapitalization(.never).autocorrectionDisabled()
                        .onSubmit { store.serverURL = server }
                    Button("Verbinden") { store.serverURL = server }
                } header: { Text("Server") } footer: {
                    Text("Simulator: http://localhost:8000. Echtes iPhone: die Adresse des Macs im WLAN, Backend mit --lan starten.")
                }
            }
            .navigationTitle("Demo")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar { ToolbarItem(placement: .confirmationAction) { Button("Fertig") { dismiss() } } }
            .onAppear { server = store.serverURL; Task { await store.loadScenarios() } }
        }
    }

    private func stateText(_ s: String?) -> String {
        switch s {
        case "playing": return String(localized: "läuft")
        case "paused": return String(localized: "pausiert")
        case "finished": return String(localized: "Tag vorbei")
        default: return ""
        }
    }

    private func control(_ symbol: String, _ action: String) -> some View {
        Button { Task { await store.control(action) } } label: {
            Image(systemName: symbol).font(.system(size: 20)).frame(width: 52, height: 44)
        }
        .buttonStyle(.bordered).tint(Theme.ink)
    }

    private func inject(_ symbol: String, _ title: LocalizedStringKey, _ what: String) -> some View {
        Button { Task { await store.control("inject", what) } } label: {
            VStack(spacing: 6) {
                Image(systemName: symbol).font(.system(size: 22)).foregroundStyle(Theme.green)
                Text(title).font(.system(size: 13, weight: .medium)).foregroundStyle(Theme.ink)
            }
            .frame(maxWidth: .infinity, minHeight: 70)
            .background(Theme.bg, in: RoundedRectangle(cornerRadius: 16, style: .continuous))
        }
    }
}
