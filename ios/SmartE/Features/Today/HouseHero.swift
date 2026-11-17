import SwiftUI

/// The "living house": sky by time of day, the sun (or moon) on its arc, the house with lit rooms, and chips for what
/// is happening right now. No kW anywhere (docs/SPEC.md §4.4).
struct HouseHero: View {
    let frame: LiveFrame
    let phase: String?

    var body: some View {
        GeometryReader { geo in
            let w = geo.size.width, h = geo.size.height
            ZStack(alignment: .topLeading) {
                LinearGradient(colors: Theme.sky(phase), startPoint: .top, endPoint: .bottom)
                sun(w: w, h: h)
                house(w: w, h: h)
                    .position(x: w / 2, y: h * 0.68)
                chips                                    // below the status bar and the clock / Demo bar
                    .padding(.horizontal, Theme.pad)
                    .padding(.top, 108)
            }
        }
        .animation(.easeInOut(duration: 0.6), value: frame.sun_position)
        .animation(.easeInOut(duration: 0.6), value: phase)
    }

    private var isNight: Bool { phase == "night" }

    private func sun(w: CGFloat, h: CGFloat) -> some View {
        let p = frame.sun_position ?? 0.5
        let x = 40 + p * (w - 80)
        let y = h * 0.6 - sin(p * .pi) * h * 0.3
        let strength = min(1, (frame.sun_kw ?? 0) / max(1, (frame.sun_peak_kw ?? 6) * 0.6))
        return ZStack {
            Circle()
                .fill(isNight ? Color.white.opacity(0.85) : Theme.sun)
                .frame(width: 46, height: 46)
                .shadow(color: Theme.sun.opacity(isNight ? 0 : 0.6 * strength), radius: 18)
                .opacity(isNight ? 1 : 0.35 + 0.65 * strength)
            if frame.cloud == true || (!isNight && strength < 0.25 && p > 0.12 && p < 0.88) {
                Image(systemName: "cloud.fill")
                    .font(.system(size: 44))
                    .foregroundStyle(.white.opacity(0.95))
                    .offset(x: 18, y: 8)
                    .transition(.opacity)
            }
        }
        .position(x: x, y: y)
    }

    private func house(w: CGFloat, h: CGFloat) -> some View {
        let width = min(w * 0.66, 300)
        let lit = (frame.leds ?? [:])
        return VStack(spacing: 0) {
            Triangle()
                .fill(Theme.terra)
                .frame(width: width * 1.12, height: width * 0.36)
                .overlay(alignment: .bottomLeading) {
                    Parallelogram()
                        .fill(Color(hex: 0x2F4A6B).opacity(0.9))
                        .frame(width: width * 0.42, height: width * 0.12)
                        .offset(x: width * 0.2, y: -width * 0.06)
                }
            ZStack {
                Rectangle().fill(.white)
                HStack(spacing: width * 0.05) {
                    ForEach(1...3, id: \.self) { i in
                        RoundedRectangle(cornerRadius: 6)
                            .fill(lit[String(i)] == true ? Theme.sunLight : Color(hex: 0xE9ECEF))
                            .overlay(RoundedRectangle(cornerRadius: 6).stroke(Theme.line))
                            .frame(width: width * 0.22, height: width * 0.2)
                    }
                }
                .offset(y: -width * 0.08)
                HStack(spacing: 10) {
                    machine("washer", running: frame.motor ?? 0 > 0)
                    machine("dryer", running: frame.machines?.first { $0.name == "Dryer" }?.running == true)
                    Spacer()
                    Image(systemName: frame.car?.home == false ? "car" : "car.fill")
                        .font(.system(size: 22))
                        .foregroundStyle(frame.car?.mode == "charging" ? Theme.green : frame.car?.mode == "powering"
                                         ? Theme.cold : Theme.muted)
                        .opacity(frame.car?.home == false ? 0.25 : 1)
                }
                .padding(.horizontal, 14)
                .offset(y: width * 0.14)
            }
            .frame(width: width, height: width * 0.56)
            .overlay(Rectangle().stroke(Theme.line, lineWidth: 2))
        }
    }

    private func machine(_ symbol: String, running: Bool) -> some View {
        Image(systemName: symbol)
            .font(.system(size: 22))
            .foregroundStyle(running ? Theme.green : Theme.muted.opacity(0.6))
            .symbolEffect(.pulse, isActive: running)
    }

    @ViewBuilder private var chips: some View {
        let running = (frame.machines ?? []).filter(\.running)
        VStack(alignment: .leading, spacing: 8) {
            if let light = frame.light {
                chip(light == "R" ? "bolt.fill" : "sun.max.fill",
                     light == "R" ? String(localized: "Strom aus dem Netz") : String(localized: "Eigener Strom"),
                     tint: light == "R" ? Theme.terra : Theme.green)
            }
            ForEach(running) { m in
                chip(Theme.symbol(m.name.lowercased()), tr("\(localizedMachine(m.name)) · fertig \(m.done_at ?? "")",
                                               "\(localizedMachine(m.name)) · done \(m.done_at ?? "")"),
                     tint: Theme.green)
            }
            if let car = frame.car, car.home, car.mode == "charging" || car.mode == "powering" {
                chip("car.fill", car.mode == "charging"
                     ? tr("Auto lädt · \(Int(car.soc * 100)) %", "Car charging · \(Int(car.soc * 100)) %")
                     : String(localized: "Auto versorgt das Haus"), tint: Theme.cold)
            }
        }
    }

    private func chip(_ symbol: String, _ text: String, tint: Color) -> some View {
        Label(text, systemImage: symbol)
            .font(.system(size: 13, weight: .medium))
            .foregroundStyle(Theme.ink)
            .labelStyle(TintedLabel(tint: tint))
            .padding(.horizontal, 12).padding(.vertical, 7)
            .background(.white.opacity(0.92), in: Capsule())
    }
}

func localizedMachine(_ name: String) -> String {
    switch name {
    case "Washer": return String(localized: "Waschmaschine")
    case "Dryer": return String(localized: "Trockner")
    case "Dishwasher": return String(localized: "Spülmaschine")
    default: return name
    }
}

struct TintedLabel: LabelStyle {
    let tint: Color
    func makeBody(configuration: Configuration) -> some View {
        HStack(spacing: 6) {
            configuration.icon.foregroundStyle(tint)
            configuration.title
        }
    }
}

struct Triangle: Shape {
    func path(in r: CGRect) -> Path {
        Path { p in
            p.move(to: CGPoint(x: r.midX, y: r.minY))
            p.addLine(to: CGPoint(x: r.maxX, y: r.maxY))
            p.addLine(to: CGPoint(x: r.minX, y: r.maxY))
            p.closeSubpath()
        }
    }
}

struct Parallelogram: Shape {
    func path(in r: CGRect) -> Path {
        Path { p in
            p.move(to: CGPoint(x: r.minX + r.width * 0.3, y: r.minY))
            p.addLine(to: CGPoint(x: r.maxX, y: r.minY))
            p.addLine(to: CGPoint(x: r.maxX - r.width * 0.3, y: r.maxY))
            p.addLine(to: CGPoint(x: r.minX, y: r.maxY))
            p.closeSubpath()
        }
    }
}
