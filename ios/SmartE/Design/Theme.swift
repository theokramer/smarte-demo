import SwiftUI

/// Design tokens from Figma (docs/SPEC.md §4.3).
enum Theme {
    static let bg = Color(hex: 0xF5F5EF)
    static let card = Color.white
    static let ink = Color(hex: 0x20251F)
    static let muted = Color(hex: 0x747970)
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

    /// Sky behind the living house, by time of day.
    static func sky(_ phase: String?) -> [Color] {
        switch phase {
        case "night": return [Color(hex: 0x26324A), Color(hex: 0x4B5670)]
        case "morning": return [Color(hex: 0xF6E3C4), Color(hex: 0xF5F5EF)]
        case "evening": return [Color(hex: 0xF0C9A6), Color(hex: 0xE9D7CC)]
        default: return [Color(hex: 0xCFE3F2), Color(hex: 0xF5F5EF)]
        }
    }

    static func symbol(_ icon: String) -> String {
        switch icon {
        case "washer": return "washer"
        case "dryer": return "dryer"
        case "dishwasher": return "dishwasher"
        case "sun": return "sun.max.fill"
        case "price": return "clock.badge.exclamationmark"
        case "bolt": return "bolt.fill"
        case "car": return "car.fill"
        default: return "circle"
        }
    }
}

extension Color {
    init(hex: UInt32) {
        self.init(red: Double((hex >> 16) & 0xFF) / 255, green: Double((hex >> 8) & 0xFF) / 255,
                  blue: Double(hex & 0xFF) / 255)
    }
}

struct Card<Content: View>: View {
    var fill: Color = Theme.card
    @ViewBuilder var content: Content
    var body: some View {
        content
            .padding(16)
            .frame(maxWidth: .infinity, alignment: .leading)
            .background(fill, in: RoundedRectangle(cornerRadius: 22, style: .continuous))
    }
}

struct PrimaryButtonStyle: ButtonStyle {
    func makeBody(configuration: Configuration) -> some View {
        configuration.label
            .font(.system(size: 17, weight: .semibold))
            .foregroundStyle(.white)
            .frame(maxWidth: .infinity, minHeight: 54)
            .background(Theme.green.opacity(configuration.isPressed ? 0.8 : 1),
                        in: RoundedRectangle(cornerRadius: 18, style: .continuous))
    }
}

/// For texts with numbers in them: German or English, like the backend (`APIClient.language`).
func tr(_ de: String, _ en: String) -> String { APIClient.language == "en" ? en : de }
