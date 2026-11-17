import Foundation

struct HomePreferences: Codable, Equatable {
    var address = "124 Maple Ave, Davis, CA"
    var panels = 15
    var direction = "southwest"
    var installDate = "2023_or_later"
    var priceType = "tou"
    var appliances: Set<String> = ["washer", "dryer", "dishwasher", "heat_pump", "water_heater", "battery", "ev"]
    var smart: Set<String> = ["dishwasher", "heat_pump", "battery", "ev"]
    var carModel = "Tesla"
    var bidirectional = "unknown"
    var batteryModel = "Other / not sure"
    var routine = "mostly_away"
    var leave = "08:00"
    var back = "18:00"
    var quietStart = "22:00"
    var quietEnd = "07:00"
    var morning = "07:30"
    var notifications = false

    static let applianceOrder = ["washer", "dishwasher", "dryer", "heat_pump", "water_heater", "battery", "ev"]
    var orderedAppliances: [String] { Self.applianceOrder.filter { appliances.contains($0) } }
    var isValid: Bool { !address.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty && (1...100).contains(panels) }
}

/// Clips timeline segments to the visible interval, including segments spanning midnight.
struct TimelineGeometry {
    static func minutes(_ time: String) -> Double {
        let parts = time.split(separator: ":").compactMap { Double($0) }
        return parts.count == 2 ? parts[0] * 60 + parts[1] : 0
    }
    static func interval(start: String, end: String, from: String, to: String) -> ClosedRange<Double>? {
        let origin = minutes(from)
        var limit = minutes(to)
        if limit <= origin { limit += 1440 }
        let a = minutes(start)
        var b = minutes(end)
        if b <= a { b += 1440 }
        for shift in [-1440.0, 0, 1440] {
            let lower = max(origin, a + shift), upper = min(limit, b + shift)
            if upper > lower { return ((lower-origin)/(limit-origin))...((upper-origin)/(limit-origin)) }
        }
        return nil
    }
    static func position(_ now: String, from: String, to: String) -> Double {
        let origin = minutes(from)
        var limit = minutes(to), current = minutes(now)
        if limit <= origin { limit += 1440; if current < origin { current += 1440 } }
        return min(1, max(0, (current-origin)/(limit-origin)))
    }
}
