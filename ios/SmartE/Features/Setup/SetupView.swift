import SwiftUI
import UserNotifications
import PhotosUI
import Vision

private enum SetupStep: Int, CaseIterable, Hashable {
    case welcome, address, solar, installation, price, value, appliances, smart, routine, message, complete
}

struct SetupView: View {
    @Environment(AppStore.self) private var store
    @Environment(\.dismiss) private var dismiss
    @Environment(\.accessibilityReduceMotion) private var reduceMotion
    var isEditing = false
    @State private var path: [SetupStep] = []
    @State private var sheet: SetupSheet?
    @State private var notificationError: String?
    @State private var photo: PhotosPickerItem?
    @State private var billText = ""
    @State private var scanning = false
    @State private var notesExpanded = false
    @State private var saving = false

    private enum SetupSheet: String, Identifiable { case solar, car, battery, tariff, bill, connection; var id: String { rawValue } }
    private var step: SetupStep { path.last ?? .welcome }
    private var p: HomePreferences { store.preferences }

    var body: some View {
        NavigationStack(path: $path) {
            screen(.welcome)
                .navigationDestination(for: SetupStep.self) { screen($0) }
        }
        .tint(Theme.green).preferredColorScheme(.light)
        .sheet(item: $sheet) { current in
            NavigationStack {
                sheetContent(current)
                    .background(Theme.bg)
                    .toolbar {
                        ToolbarItem(placement: .confirmationAction) { Button("Done") { sheet = nil }.fontWeight(.semibold) }
                    }
            }.presentationDetents(current == .car || current == .battery ? [.medium, .large] : [.large])
                .presentationDragIndicator(.visible)
        }
        .onChange(of: photo) { _, value in
            guard let value else { return }
            Task { await readBill(value) }
        }
    }

    private func screen(_ current: SetupStep) -> some View {
        VStack(spacing: 0) {
            if current != .welcome && current != .complete { progress(current) }
            GeometryReader { geo in
                ScrollView {
                    VStack(alignment: .leading, spacing: 20) {
                        content(current)
                    }.padding(.horizontal, Theme.pad).padding(.top, current == .welcome ? 8 : 16)
                        .padding(.bottom, 20).frame(maxWidth: .infinity)
                        .frame(minHeight: current == .complete ? geo.size.height : nil)
                }.scrollIndicators(.hidden).scrollDismissesKeyboard(.interactively)
            }
            if let error = store.actionError, current == .message || current == .complete {
                InlineError(message: error).padding(.horizontal, Theme.pad)
            }
            actions(current).padding(.horizontal, Theme.pad).padding(.top, 8).padding(.bottom, 12)
        }
        .background(Theme.bg).foregroundStyle(Theme.ink)
        .toolbar(.hidden, for: .navigationBar)
        .accessibilityIdentifier("setup-\(current.rawValue)")
        .overlay(alignment: .topTrailing) {
            if isEditing && current == .welcome {
                Button("Close") { dismiss() }.padding().background(Theme.bg, in: Capsule())
            }
        }
    }

    private func progress(_ current: SetupStep) -> some View {
        HStack(spacing: 14) {
            Button { if !path.isEmpty { path.removeLast() } } label: {
                DesignIcon(name: "77-39-imgFrame", size: 18).frame(width: 38, height: 38).background(.white, in: Circle())
            }.frame(width: 44, height: 44).accessibilityLabel("Back")
            HStack(spacing: 4) {
                ForEach(1...9, id: \.self) { index in Capsule().fill(index <= current.rawValue ? Theme.green : Theme.line).frame(height: 5) }
            }.accessibilityElement().accessibilityLabel("Step \(current.rawValue) of 9")
        }.padding(.horizontal, Theme.pad).padding(.vertical, 4)
    }

    @ViewBuilder private func content(_ current: SetupStep) -> some View {
        @Bindable var store = store
        switch current {
        case .welcome:
            GeometryReader { geo in
                Image("77-15-imgMapleHouse").resizable().scaledToFill().frame(width: geo.size.width, height: geo.size.height).clipped().accessibilityHidden(true)
            }.aspectRatio(358.0 / 400, contentMode: .fit)
                .clipShape(RoundedRectangle(cornerRadius: 24))
            VStack(alignment: .leading, spacing: 12) {
                Text("Use your own\nsunshine.\nPay less.").font(Theme.font(36, .medium)).fixedSize(horizontal: false, vertical: true)
                Text("We tell you the best time to run your machines. That’s it.").font(Theme.font(17)).foregroundStyle(Theme.muted).lineSpacing(3)
            }.padding(.top, 8)
        case .address:
            question("Where’s your home?", "So we know your sun and your electricity company.")
            HStack(spacing: 12) {
                DesignIcon(name: "77-39-imgFrame1")
                TextField("Your address", text: $store.preferences.address).textContentType(.fullStreetAddress).font(Theme.font(17))
                    .submitLabel(.done).accessibilityIdentifier("homeAddress")
            }.padding(16).background(.white, in: RoundedRectangle(cornerRadius: 18))
                .overlay(RoundedRectangle(cornerRadius: 18).stroke(Theme.green, lineWidth: 1.5))
            DemoMap().frame(height: 210).clipShape(RoundedRectangle(cornerRadius: 20))
            Label("Demo home · sample location", systemImage: "checkmark").font(Theme.font(14, .semibold)).foregroundStyle(Theme.green)
                .padding(12).background(Theme.greenLight, in: Capsule())
        case .solar:
            question("Your solar panels", "A sample roof for your demo home.")
            GeometryReader { geo in
                Image("77-85-imgRoofPhoto").resizable().scaledToFill().frame(width: geo.size.width, height: geo.size.height).clipped().accessibilityHidden(true)
            }.frame(height: 250)
                .overlay(alignment: .bottomLeading) {
                    Label("About \(p.panels) panels", systemImage: "sun.max").font(Theme.font(14, .semibold)).foregroundStyle(Theme.green)
                        .padding(12).background(.white, in: Capsule()).padding(14)
                }.clipShape(RoundedRectangle(cornerRadius: 24))
            Text("On a sunny day your panels can make more power than your home uses.").font(Theme.font(16)).foregroundStyle(Theme.muted)
            Button { sheet = .solar } label: { Label("Add more details (size, roof direction)", systemImage: "chevron.right").labelStyle(.titleAndIcon) }
                .font(Theme.font(15, .medium)).frame(minHeight: 44)
        case .installation:
            question("When did you get your solar?", "This helps work out what you earn for extra power.")
            VStack(spacing: 12) {
                choice("Before 2023", selected: p.installDate == "before_2023") { store.preferences.installDate = "before_2023"; next() }
                choice("2023 or later", selected: p.installDate == "2023_or_later") { store.preferences.installDate = "2023_or_later"; next() }
                choice("I’m not sure", detail: "No problem, you can update it later.", selected: p.installDate == "unknown") { store.preferences.installDate = "unknown"; next() }
            }
            note("What this means for you", "Your tariff determines what you earn for exported power. Using your own sunshine can save more.", fill: Theme.sunLight)
            Button("I know my exact plan (NEM 2, Net Billing…)  ›") { sheet = .tariff }.font(Theme.font(15, .medium)).frame(minHeight: 44)
        case .price:
            question("Is electricity more expensive at some hours?", "Not sure? Pick “I don’t know”, or scan your bill.")
            VStack(spacing: 12) {
                choice("Yes, some hours cost more", detail: "Time-of-use or a dynamic tariff.", selected: p.priceType == "tou") { store.preferences.priceType = "tou"; next() }
                choice("No, same price all day", selected: p.priceType == "flat") { store.preferences.priceType = "flat"; next() }
                choice("I don’t know", detail: "You can add your plan later.", selected: p.priceType == "unknown") { store.preferences.priceType = "unknown"; next() }
            }
            note("Your plan", "We’ll keep big machines out of pricey hours when possible.", fill: Theme.terraLight)
            PhotosPicker(selection: $photo, matching: .images) {
                HStack(spacing: 12) {
                    Image(systemName: "camera").foregroundStyle(Theme.green)
                    VStack(alignment: .leading, spacing: 3) {
                        Text(scanning ? "Reading your bill…" : "Scan your bill").font(Theme.font(16, .medium))
                        Text("Choose a photo, then review its details").font(Theme.font(13)).foregroundStyle(Theme.muted)
                    }
                    Spacer(); Image(systemName: "chevron.right").font(.caption)
                }.padding(16).background(.white, in: RoundedRectangle(cornerRadius: 18))
            }.buttonStyle(.plain).disabled(scanning)
        case .value:
            question("Here’s the trick", "Your extra sunshine is worth more at home.")
            HStack(alignment: .bottom, spacing: 32) {
                coin("4¢", caption: "If you sell it\nto the grid", diameter: 56, emphasized: false)
                coin("39¢", caption: "If you use it\nyourself", diameter: 150, emphasized: true)
            }.frame(maxWidth: .infinity).padding(.vertical, 28).background(.white, in: RoundedRectangle(cornerRadius: 28))
            note("So the plan is simple:", "Run your big machines while the sun is out. We’ll tell you when.", fill: Theme.sunLight)
            DisclosureGroup(isExpanded: $notesExpanded) {
                Text("Illustrative California rates: about 39¢ to buy and 4¢ to sell per kWh. Actual prices depend on your tariff, hour and location. Your daily demo uses its own scenario’s prices.").font(Theme.font(14)).foregroundStyle(Theme.muted).padding(.top, 8)
            } label: { Text("How we got these numbers").font(Theme.font(15, .semibold)) }
                .padding(16).background(.white, in: RoundedRectangle(cornerRadius: 18))
        case .appliances:
            question("What do you have at home?", "Tap everything you have.")
            ApplianceHouse(selected: $store.preferences.appliances) { kind in
                if kind == "ev" { sheet = .car }
                if kind == "battery" { sheet = .battery }
            }
            Text("\(p.appliances.count) selected").font(Theme.font(15, .semibold)).foregroundStyle(Theme.green).frame(maxWidth: .infinity)
        case .smart:
            question("Which ones can you start from your phone?", "Tap them. We’ll plan automatic starts for those.")
            LazyVGrid(columns: [GridItem(.flexible()), GridItem(.flexible())], spacing: 12) {
                ForEach(p.orderedAppliances, id: \.self) { kind in
                    Button {
                        if p.smart.contains(kind) { store.preferences.smart.remove(kind) } else { store.preferences.smart.insert(kind) }
                    } label: {
                        VStack(alignment: .leading, spacing: 6) {
                            HStack {
                                DesignIcon(name: Theme.asset(kind), size: 22).frame(width: 38, height: 38).background(Theme.bg, in: Circle())
                                Spacer()
                                Image(systemName: "wifi").font(.system(size: 12)).foregroundStyle(p.smart.contains(kind) ? .white : Theme.muted)
                                    .frame(width: 24, height: 24).background(p.smart.contains(kind) ? Theme.green : Theme.bg, in: Circle())
                            }
                            Text(localizedMachine(kind)).font(Theme.font(15, .medium))
                            Text(p.smart.contains(kind) ? "Smart · starts itself" : "Manual · we remind you").font(Theme.font(11)).foregroundStyle(Theme.muted)
                        }.frame(maxWidth: .infinity, alignment: .leading).padding(14)
                            .background(p.smart.contains(kind) ? Theme.greenLight : .white, in: RoundedRectangle(cornerRadius: 20))
                            .overlay(RoundedRectangle(cornerRadius: 20).stroke(p.smart.contains(kind) ? Theme.green : Theme.line, lineWidth: 1.5))
                    }.buttonStyle(.plain).contextMenu {
                        if kind == "ev" { Button("Car details") { sheet = .car } }
                        else if kind == "battery" { Button("Battery details") { sheet = .battery } }
                        Button("Use manual reminders") { store.preferences.smart.remove(kind) }
                    }.accessibilityAddTraits(p.smart.contains(kind) ? .isSelected : [])
                }
            }
            Label("Demo devices are controlled by the running scenario. Your choices are saved for your home.", systemImage: "info.circle")
                .font(Theme.font(13)).foregroundStyle(Theme.muted)
        case .routine:
            question("Are you home during the day?", "So we know when to remind you.")
            VStack(spacing: 12) {
                choice("Mostly home", selected: p.routine == "mostly_home") { store.preferences.routine = "mostly_home"; next() }
                choice("Mostly away", detail: "Work, school… we’ll plan before you leave.", selected: p.routine == "mostly_away") { store.preferences.routine = "mostly_away"; next() }
                choice("It changes", selected: p.routine == "changes") { store.preferences.routine = "changes"; next() }
            }
            Card {
                VStack(spacing: 12) {
                    timeRow("Usually leave", time: $store.preferences.leave)
                    timeRow("Usually back", time: $store.preferences.back)
                    timeRow("Quiet hours start", time: $store.preferences.quietStart)
                    timeRow("Quiet hours end", time: $store.preferences.quietEnd)
                }
            }
        case .message:
            question("One short message\nevery morning", "What to do before you leave. Nothing else.")
            Card {
                HStack(alignment: .top, spacing: 12) {
                    DesignIcon(name: "78-602-imgFrame1", size: 24).frame(width: 40, height: 40).background(Theme.green, in: RoundedRectangle(cornerRadius: 10))
                    VStack(alignment: .leading, spacing: 4) {
                        HStack { Text("SmartE").font(Theme.font(14, .semibold)); Spacer(); Text(p.morning).font(Theme.font(13)).foregroundStyle(Theme.muted) }
                        Text("Sunny today. Put the laundry in and set the timer to 4 hours.").font(Theme.font(15))
                    }
                }
            }.shadow(color: .black.opacity(0.06), radius: 10, y: 6)
            Card { timeRow("Every morning at", time: $store.preferences.morning) }
            if let notificationError { InlineError(message: notificationError) }
        case .complete:
            Spacer(minLength: 40)
            VStack(spacing: 24) {
                DesignIcon(name: "78-661-imgFrame", size: 68).frame(width: 150, height: 150).background(Theme.sunLight, in: Circle())
                Text("You’re all set!").font(Theme.font(34, .medium))
                Text("Your home is ready.\nLet’s find the best time for your machines.").font(Theme.font(17)).foregroundStyle(Theme.muted).multilineTextAlignment(.center)
            }.frame(maxWidth: .infinity)
            Spacer(minLength: 100)
        }
    }

    @ViewBuilder private func actions(_ current: SetupStep) -> some View {
        VStack(spacing: 6) {
            switch current {
            case .installation, .price, .routine:
                Text("Tap one to continue").font(Theme.font(13)).foregroundStyle(Theme.muted).padding(.vertical, 8)
            case .welcome:
                Button("Get started") { next() }.buttonStyle(PrimaryButtonStyle()).accessibilityIdentifier("getStarted")
                Text("Takes about 1 minute").font(Theme.font(13)).foregroundStyle(Theme.muted)
            case .solar:
                Button("Yes, that’s right") { next() }.buttonStyle(PrimaryButtonStyle())
                Button("Not quite") { sheet = .solar }.font(Theme.font(16, .medium)).frame(minHeight: 44)
            case .value:
                Button("Got it") { next() }.buttonStyle(PrimaryButtonStyle())
            case .smart:
                Button("Continue") { next() }.buttonStyle(PrimaryButtonStyle())
                Button("None of them") { store.preferences.smart = []; next() }.font(Theme.font(16, .medium)).frame(minHeight: 44)
            case .message:
                Button { Task { await finish(notifications: true) } } label: {
                    if saving { ProgressView().tint(.white) } else { Text("Turn on morning message") }
                }.buttonStyle(PrimaryButtonStyle()).disabled(saving)
                Button("Maybe later") { Task { await finish(notifications: false) } }.font(Theme.font(16, .medium)).frame(minHeight: 44).disabled(saving)
                if store.actionError != nil { Button("Connection settings") { store.showDemo = true } }
            case .complete:
                Button("Show me my day") {
                    store.hasOnboarded = true
                    if isEditing { dismiss() }
                }.buttonStyle(PrimaryButtonStyle())
            default:
                Button("Continue") { next() }.buttonStyle(PrimaryButtonStyle()).disabled(current == .address && !p.isValid)
            }
        }
    }

    private func next() { if let next = SetupStep(rawValue: step.rawValue + 1) { path.append(next) } }
    private func question(_ title: String, _ subtitle: String) -> some View {
        VStack(alignment: .leading, spacing: 10) {
            Text(title).font(Theme.font(30)).fixedSize(horizontal: false, vertical: true)
            Text(subtitle).font(Theme.font(16)).foregroundStyle(Theme.muted).fixedSize(horizontal: false, vertical: true).lineSpacing(3)
        }
    }
    private func choice(_ title: String, detail: String? = nil, selected: Bool, action: @escaping () -> Void) -> some View {
        Button(action: action) {
            HStack(spacing: 12) {
                VStack(alignment: .leading, spacing: 5) {
                    Text(title).font(Theme.font(17, .medium)).foregroundStyle(selected ? Theme.green : Theme.ink)
                    if let detail { Text(detail).font(Theme.font(13)).foregroundStyle(Theme.muted) }
                }
                Spacer(minLength: 0)
                Image(systemName: selected ? "checkmark.circle.fill" : "circle").font(.system(size: 25)).foregroundStyle(selected ? Theme.green : Theme.line)
            }.padding(20).frame(maxWidth: .infinity, minHeight: 64, alignment: .leading)
                .background(selected ? Theme.greenLight : .white, in: RoundedRectangle(cornerRadius: 20))
                .overlay(RoundedRectangle(cornerRadius: 20).stroke(selected ? Theme.green : Theme.line, lineWidth: selected ? 1.5 : 1))
        }.buttonStyle(.plain).accessibilityAddTraits(selected ? .isSelected : [])
    }
    private func note(_ title: String, _ body: String, fill: Color) -> some View {
        Card(fill: fill) {
            VStack(alignment: .leading, spacing: 6) {
                Text(title).font(Theme.font(14, .semibold)).foregroundStyle(Theme.green)
                Text(body).font(Theme.font(15)).fixedSize(horizontal: false, vertical: true).lineSpacing(3)
            }
        }
    }
    private func coin(_ value: String, caption: String, diameter: CGFloat, emphasized: Bool) -> some View {
        VStack(spacing: 12) {
            Text(value).font(Theme.font(emphasized ? 40 : 16, .semibold)).foregroundStyle(Color(hex: 0x6A4B08))
                .frame(width: diameter, height: diameter).background(Theme.sun, in: Circle())
                .overlay(Circle().stroke(Color(hex: 0xD5A02D), lineWidth: emphasized ? 5 : 2))
            Text(caption).font(Theme.font(14, emphasized ? .semibold : .regular)).multilineTextAlignment(.center).foregroundStyle(emphasized ? Theme.green : Theme.muted)
        }.frame(maxWidth: .infinity)
    }

    @ViewBuilder private func sheetContent(_ current: SetupSheet) -> some View {
        @Bindable var store = store
        switch current {
        case .solar:
            Form {
                Section("Tell us more about your solar") {
                    Stepper("Number of panels: \(p.panels)", value: $store.preferences.panels, in: 1...100)
                    LabeledContent("Estimated system size", value: String(format: "%.1f kW", Double(p.panels) * 0.4))
                    Picker("Roof faces", selection: $store.preferences.direction) {
                        ForEach(["east", "south", "southwest", "west"], id: \.self) { Text($0.capitalized).tag($0) }
                    }
                }
                Section { Text("Your demo uses example solar data. Aerial roof detection and solar-provider connections are not connected to this demo.") }
            }.navigationTitle("Solar details").navigationBarTitleDisplayMode(.inline)
        case .car:
            ScrollView {
                VStack(alignment: .leading, spacing: 18) {
                    Label("Electric car", systemImage: "car").font(Theme.font(15, .semibold)).foregroundStyle(Theme.green)
                    Text("Can your car power your home?").font(Theme.font(23))
                    Text("Also called bidirectional charging. Not sure? Check your car and charger specifications.").font(Theme.font(14)).foregroundStyle(Theme.muted)
                    Picker("Can power home", selection: $store.preferences.bidirectional) {
                        Text("Yes").tag("yes"); Text("No").tag("no"); Text("Not sure").tag("unknown")
                    }.pickerStyle(.segmented)
                    Text("Which car?").font(Theme.font(13)).foregroundStyle(Theme.muted)
                    Picker("Car model", selection: $store.preferences.carModel) {
                        ForEach(["Tesla", "Ford", "Hyundai / Kia", "Other"], id: \.self) { Text($0) }
                    }.pickerStyle(.menu)
                    Button("Done") { sheet = nil }.buttonStyle(PrimaryButtonStyle())
                }.padding(22)
            }
        case .battery:
            Form {
                Section("Which battery do you have?") {
                    Picker("Battery", selection: $store.preferences.batteryModel) {
                        ForEach(["Tesla Powerwall", "Enphase", "FranklinWH", "Other / not sure"], id: \.self) { Text($0) }
                    }.pickerStyle(.inline)
                }
            }.navigationTitle("Home battery").navigationBarTitleDisplayMode(.inline)
        case .tariff:
            Form {
                Section("How your price works") {
                    Picker("Price type", selection: $store.preferences.priceType) {
                        Text("Time-of-use").tag("tou"); Text("Fixed price").tag("flat"); Text("Dynamic price").tag("dynamic"); Text("Not sure").tag("unknown")
                    }.pickerStyle(.inline)
                }
            }.navigationTitle("Electricity plan").navigationBarTitleDisplayMode(.inline)
        case .bill:
            ScrollView {
                VStack(alignment: .leading, spacing: 20) {
                    Text("Review your bill").font(Theme.font(28, .medium))
                    Text("Check the recognized text before choosing your price type. Your photo stays on this device.").font(Theme.font(15)).foregroundStyle(Theme.muted)
                    Text(billText).font(Theme.font(14)).textSelection(.enabled)
                    Button("Choose price type") { sheet = .tariff }.buttonStyle(PrimaryButtonStyle())
                }.padding(22)
            }
        case .connection:
            DemoPanel()
        }
    }

    private func timeRow(_ title: String, time: Binding<String>) -> some View {
        DatePicker(title, selection: Binding(get: {
            let date = DateFormatter(); date.dateFormat = "HH:mm"; return date.date(from: time.wrappedValue) ?? Date()
        }, set: { value in
            let date = DateFormatter(); date.dateFormat = "HH:mm"; time.wrappedValue = date.string(from: value)
        }), displayedComponents: .hourAndMinute).font(Theme.font(15)).tint(Theme.green)
    }

    private func finish(notifications: Bool) async {
        saving = true; defer { saving = false }
        if notifications {
            do {
                guard try await Reminders.permission() else { notificationError = "Notifications are off. You can enable them in iPhone Settings or continue with “Maybe later”."; return }
                UIApplication.shared.registerForRemoteNotifications()
            } catch { notificationError = error.localizedDescription; return }
        }
        store.preferences.notifications = notifications
        if await store.savePreferences() { notificationError = nil; next() }
    }

    private func readBill(_ item: PhotosPickerItem) async {
        scanning = true; defer { scanning = false }
        do {
            guard let data = try await item.loadTransferable(type: Data.self) else { return }
            let text = try await Task.detached {
                let request = VNRecognizeTextRequest(); request.recognitionLevel = .accurate
                try VNImageRequestHandler(data: data).perform([request])
                return (request.results ?? []).compactMap { $0.topCandidates(1).first?.string }.joined(separator: "\n")
            }.value
            billText = text.isEmpty ? "No readable text found. Try a sharper photo." : text
            sheet = .bill
        } catch { billText = "Couldn’t read this photo. " + error.localizedDescription; sheet = .bill }
    }
}

private struct DemoMap: View {
    var body: some View {
        GeometryReader { geo in
            ZStack {
                Color(hex: 0xE8EBDD)
                Rectangle().fill(.white).frame(width: 420, height: 20).rotationEffect(.degrees(-12)).offset(y: -40)
                Rectangle().fill(.white).frame(width: 20, height: 280).rotationEffect(.degrees(8)).offset(x: -35)
                Rectangle().fill(.white).frame(width: 420, height: 12).rotationEffect(.degrees(-12)).offset(y: 55)
                RoundedRectangle(cornerRadius: 12).fill(Theme.greenLight).frame(width: 90, height: 65).offset(x: -108, y: -45)
                RoundedRectangle(cornerRadius: 12).fill(Theme.greenLight).frame(width: 100, height: 80).offset(x: 105, y: 55)
                DesignIcon(name: "77-39-imgHomeArea", size: 68)
                DesignIcon(name: "77-39-imgMapPin", size: 22).frame(width: 38, height: 38).background(Theme.green, in: Circle())
                Text("Maple House").font(Theme.font(12, .medium)).padding(.horizontal, 22).padding(.vertical, 7).background(.white, in: Capsule()).offset(y: 45)
                Text("Maple Ave").font(Theme.font(11)).foregroundStyle(Theme.muted).rotationEffect(.degrees(-12)).offset(x: 72, y: -50)
            }.frame(width: geo.size.width, height: geo.size.height)
        }.accessibilityLabel("Illustration of the demo home’s location")
    }
}

private struct ApplianceHouse: View {
    @Binding var selected: Set<String>
    var details: (String) -> Void
    @Environment(\.dynamicTypeSize) private var typeSize
    private let spots: [(String, CGFloat, CGFloat)] = [
        ("washer", 0.16, 0.36), ("dryer", 0.42, 0.39), ("heat_pump", 0.09, 0.64),
        ("dishwasher", 0.36, 0.63), ("battery", 0.78, 0.67), ("water_heater", 0.51, 0.93), ("ev", 0.87, 0.90)
    ]
    var body: some View {
        if typeSize.isAccessibilitySize {
            VStack {
                ForEach(HomePreferences.applianceOrder, id: \.self) { kind in
                    Toggle(localizedMachine(kind), isOn: Binding(get: { selected.contains(kind) }, set: { on in if on { selected.insert(kind) } else { selected.remove(kind) } }))
                }
            }
        } else {
            GeometryReader { geo in
                Image("78-385-imgMapleHouseCutaway").resizable().scaledToFill().frame(width: geo.size.width, height: geo.size.height).clipped()
                HStack(spacing: 5) { DesignIcon(name: "78-385-imgSun", size: 14); Text("Solar · always on").font(Theme.font(11)) }.foregroundStyle(Color(hex: 0x81631C))
                    .padding(.horizontal, 12).padding(.vertical, 7).background(Theme.sunLight, in: Capsule())
                    .position(x: geo.size.width * 0.70, y: 18)
                ForEach(spots, id: \.0) { kind, x, y in
                    Button {
                        if selected.contains(kind) { selected.remove(kind) }
                        else { selected.insert(kind); if kind == "ev" || kind == "battery" { details(kind) } }
                    } label: {
                        HStack(spacing: 5) {
                            Image(systemName: selected.contains(kind) ? "checkmark.circle.fill" : "plus.circle").font(.system(size: 16))
                            Text(kind == "heat_pump" ? "AC" : kind == "ev" ? "EV" : localizedMachine(kind)).font(Theme.font(12, .semibold))
                        }.foregroundStyle(Theme.green).padding(.horizontal, 8).padding(.vertical, 7).background(.white, in: Capsule())
                            .overlay(Capsule().stroke(Theme.green)).frame(minHeight: 44)
                    }.buttonStyle(.plain).position(x: geo.size.width * x, y: geo.size.height * y)
                        .accessibilityAddTraits(selected.contains(kind) ? .isSelected : [])
                        .contextMenu { if kind == "ev" || kind == "battery" { Button("Edit details") { details(kind) } } }
                }
            }.aspectRatio(358.0 / 418, contentMode: .fit).clipShape(RoundedRectangle(cornerRadius: 20))
        }
    }
}
