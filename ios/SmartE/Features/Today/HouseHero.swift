import SwiftUI

/// The original Figma artwork, with live labels above it. Its crop is shared by all three tabs.
struct HouseHero: View {
    let frame: LiveFrame
    var phase: String? = nil
    var caption: String? = nil
    var savings: [String] = []
    private var evening: Bool { phase == "evening" || phase == "night" }
    private var morning: Bool { phase == "morning" }

    var body: some View {
        GeometryReader { geo in
            let scale = geo.size.width / 402
            ZStack(alignment: .topLeading) {
                Color(hex: 0xF2EBDB)
                Image("86-408-imgHouse").resizable().scaledToFill()
                    .frame(width: geo.size.width, height: 469 * scale).clipped().offset(y: 24 * scale)
                LinearGradient(stops: evening ? [
                    .init(color: Color(hex: 0x8C80AD), location: 0),
                    .init(color: Color(hex: 0xF5D1BD), location: 0.55),
                    .init(color: Color(hex: 0xE5D9D9), location: 1)
                ] : [
                    .init(color: Color(hex: morning ? 0xB9CCD7 : 0xFFE59E), location: 0),
                    .init(color: .white, location: 0.7)
                ], startPoint: .top, endPoint: .bottom)
                .frame(height: 470 * scale).blendMode(.multiply)
                let x: CGFloat = evening ? 350 : morning ? 65 : 215
                let y: CGFloat = evening || morning ? 95 : 70
                DesignIcon(name: evening ? "86-594-imgGlow" : "86-408-imgGlow", size: 180 * scale)
                    .position(x: x * scale, y: y * scale)
                DesignIcon(name: evening ? "86-594-imgMoon" : "86-408-imgSun", size: 50 * scale)
                    .position(x: x * scale, y: y * scale)
                if let caption {
                    bubble(caption, dot: false).position(x: geo.size.width / 2, y: 120 * scale)
                } else if savings.isEmpty {
                    if let machine = frame.machines?.first(where: \.running) {
                        bubble(localizedMachine(machine.name) + " · " + tr("läuft", "running"))
                            .offset(x: 20 * scale, y: 151 * scale)
                    }
                    if let car = frame.car, car.home, ["charging", "powering"].contains(car.mode) {
                        bubble(car.mode == "charging" ? tr("Auto · lädt", "Car · charging") : tr("Auto versorgt das Haus", "Car · powering your home"))
                            .frame(maxWidth: .infinity, alignment: .trailing).padding(.trailing, 22)
                            .offset(y: 280 * scale)
                    }
                }
                ForEach(Array(savings.prefix(3).enumerated()), id: \.offset) { index, text in
                    bubble(text, dot: false, green: true)
                        .offset(x: [40.0, 150.0, 278.0][index] * scale, y: [150.0, 120.0, 282.0][index] * scale)
                }
            }.clipped()
        }.accessibilityHidden(true)
    }

    private func bubble(_ text: String, dot: Bool = true, green: Bool = false) -> some View {
        HStack(spacing: 6) {
            if dot { Circle().fill(Theme.green).frame(width: 8, height: 8) }
            Text(text).font(Theme.font(13, .semibold)).foregroundStyle(green ? Theme.green : Theme.ink)
        }.padding(.horizontal, 12).padding(.vertical, 7).background(.white, in: Capsule())
            .shadow(color: .black.opacity(0.10), radius: 5, y: 3)
    }
}

struct LivingScreen<Content: View>: View {
    @Environment(AppStore.self) private var store
    var phase: String? = nil
    var caption: String? = nil
    var savings: [String] = []
    @ViewBuilder var content: Content
    var body: some View {
        GeometryReader { geo in
            let heroHeight = geo.size.width * 384 / 402
            ScrollView {
                VStack(spacing: -32) {
                    HouseHero(frame: store.frame, phase: phase, caption: caption, savings: savings)
                        .frame(height: heroHeight)
                    VStack(alignment: .leading, spacing: 14) { content; Spacer(minLength: 0) }
                        .padding(.horizontal, Theme.pad).padding(.top, 22).padding(.bottom, 24)
                        .frame(maxWidth: .infinity, minHeight: max(0, geo.size.height + geo.safeAreaInsets.top - heroHeight + 32), alignment: .topLeading)
                        .background(Theme.bg, in: UnevenRoundedRectangle(topLeadingRadius: 32, topTrailingRadius: 32))
                }
            }.scrollIndicators(.hidden).ignoresSafeArea(edges: .top)
        }
        .background(Theme.bg)
        .overlay(alignment: .topTrailing) {
            Button { store.showSettings = true } label: {
                Image(systemName: "ellipsis").font(.system(size: 17, weight: .semibold))
                    .foregroundStyle(Theme.ink).frame(width: 44, height: 44)
                    .background(.white.opacity(0.88), in: Circle())
            }.padding(.trailing, 16).padding(.top, 4).accessibilityLabel(tr("Einstellungen und Demo", "Settings and demo"))
        }
    }
}
