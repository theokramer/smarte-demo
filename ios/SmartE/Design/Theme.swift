import SwiftUI

/// SmartE Simple v3 tokens. The Figma design intentionally uses a light, warm palette.
enum Theme {
    static let bg = Color(hex: 0xF5F5EF)
    static let card = Color.white
    static let ink = Color(hex: 0x20251F)
    static let muted = Color(hex: 0x74796F)
    static let line = Color(hex: 0xE2E5DB)
    static let green = Color(hex: 0x527346)
    static let greenLight = Color(hex: 0xDDE9D2)
    static let sun = Color(hex: 0xE6BA4B)
    static let sunLight = Color(hex: 0xF9F0CD)
    static let terra = Color(hex: 0xA56C59)
    static let terraLight = Color(hex: 0xEEDDD5)
    static let terraSegment = Color(hex: 0xE0B09F)
    static let cold = Color(hex: 0x6E9BC9)
    static let pad: CGFloat = 22

    static func font(_ size: CGFloat, _ weight: Font.Weight = .regular) -> Font {
        let name = weight == .semibold || weight == .bold ? "Inter-SemiBold" : weight == .medium ? "Inter-Medium" : "Inter-Regular"
        return .custom(name, size: size, relativeTo: size >= 28 ? .title : size <= 14 ? .caption : .body)
    }
    static func symbol(_ icon: String) -> String {
        switch icon {
        case "washer": return "washer"
        case "dryer": return "dryer"
        case "dishwasher": return "dishwasher"
        case "sun": return "sun.max"
        case "price": return "clock"
        case "car", "ev": return "car"
        default: return "bolt"
        }
    }
    static func asset(_ icon: String) -> String {
        switch icon.lowercased() {
        case "washer": return "78-509-imgWasher"
        case "dryer": return "78-509-imgDryer"
        case "dishwasher": return "78-509-imgDish"
        case "car", "ev": return "78-509-imgCar"
        case "ac", "heat_pump": return "78-509-imgAc"
        case "water_heater": return "78-509-imgFlame"
        case "battery": return "78-509-imgBattery"
        case "savings": return "86-594-imgFrame5"
        default: return "86-408-imgFrame"
        }
    }
}

extension Color {
    init(hex: UInt32) {
        self.init(red: Double((hex >> 16) & 0xFF) / 255, green: Double((hex >> 8) & 0xFF) / 255, blue: Double(hex & 0xFF) / 255)
    }
}

struct DesignIcon: View {
    let name: String
    var size: CGFloat = 20
    var body: some View {
        Image(name).resizable().scaledToFit().frame(width: size, height: size).accessibilityHidden(true)
    }
}

struct Card<Content: View>: View {
    var fill: Color = Theme.card
    @ViewBuilder var content: Content
    var body: some View {
        content.padding(16).frame(maxWidth: .infinity, alignment: .leading)
            .background(fill, in: RoundedRectangle(cornerRadius: 20, style: .continuous))
    }
}

struct PrimaryButtonStyle: ButtonStyle {
    @Environment(\.isEnabled) private var enabled
    func makeBody(configuration: Configuration) -> some View {
        configuration.label.font(Theme.font(17, .semibold)).multilineTextAlignment(.center)
            .foregroundStyle(.white).padding(.horizontal, 16).padding(.vertical, 16)
            .frame(maxWidth: .infinity, minHeight: 56)
            .background(Theme.green.opacity(enabled ? (configuration.isPressed ? 0.8 : 1) : 0.45),
                        in: RoundedRectangle(cornerRadius: 18, style: .continuous))
    }
}

struct ScreenHeading: View {
    let eyebrow: String
    let title: String
    var subtitle: String? = nil
    var body: some View {
        VStack(alignment: .leading, spacing: 6) {
            Text(eyebrow).font(Theme.font(14, .medium)).foregroundStyle(Theme.muted)
            Text(title).font(Theme.font(28, .medium)).foregroundStyle(Theme.ink).fixedSize(horizontal: false, vertical: true)
            if let subtitle, !subtitle.isEmpty {
                Text(subtitle).font(Theme.font(15)).foregroundStyle(Theme.muted).fixedSize(horizontal: false, vertical: true)
            }
        }
    }
}

struct InlineError: View {
    let message: String
    var retry: (() -> Void)? = nil
    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            Label(message, systemImage: "exclamationmark.circle").font(Theme.font(14)).foregroundStyle(Theme.terra)
            if let retry { Button(tr("Erneut versuchen", "Try again"), action: retry).font(Theme.font(14, .semibold)) }
        }.padding(14).frame(maxWidth: .infinity, alignment: .leading)
            .background(Theme.terraLight, in: RoundedRectangle(cornerRadius: 16))
    }
}

func tr(_ de: String, _ en: String) -> String { APIClient.language == "en" ? en : de }
func localizedMachine(_ name: String) -> String {
    switch name.lowercased() {
    case "washer": return tr("Waschmaschine", "Washer")
    case "dryer": return tr("Trockner", "Dryer")
    case "dishwasher": return tr("Spülmaschine", "Dishwasher")
    case "ev", "car": return tr("Auto", "Car")
    case "heat_pump": return tr("Wärmepumpe", "AC / heat pump")
    case "water_heater": return tr("Warmwasser", "Water heater")
    case "battery": return tr("Hausspeicher", "Home battery")
    default: return name
    }
}
