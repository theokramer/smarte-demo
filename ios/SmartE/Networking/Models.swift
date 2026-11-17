import Foundation

// The backend's JSON (docs/SPEC.md §6.3/§6.4). Everything is optional so an idle backend or a newer one never breaks the app.

struct LiveFrame: Codable, Equatable {
    struct Chapter: Codable, Equatable, Hashable { let at: String; let title: String }
    struct People: Codable, Equatable { let home: Bool; let awake: Bool }
    struct Car: Codable, Equatable { let home: Bool; let soc: Double; let mode: String; let kw: Double }
    struct Flows: Codable, Equatable {
        let to_house: Double; let to_car: Double; let to_grid: Double; let from_grid: Double; let from_car: Double
    }
    struct Machine: Codable, Equatable, Identifiable {
        let name: String; let state: String; let status: String; let running: Bool; let done_at: String?
        var id: String { name }
    }
    struct Prices: Codable, Equatable { let buy: Double; let sell: Double; let buy_text: String; let sell_text: String }
    struct Money: Codable, Equatable { let today: Double; let baseline_today: Double; let saved_today: Double }

    var t: String?
    var clock: String?
    var state: String?
    var scenario: String?
    var speed: Double?
    var chapter: Chapter?
    var chapters: [Chapter]?
    var phase: String?
    var sun_position: Double?
    var sun_kw: Double?
    var sun_peak_kw: Double?
    var cloud: Bool?
    var t_out: Double?
    var t_in: Double?
    var tank_c: Int?
    var people: People?
    var car: Car?
    var flows: Flows?
    var devices: [String: String]?
    var machines: [Machine]?
    var prices: Prices?
    var currency: String?
    var money: Money?
    var leds: [String: Bool]?
    var motor: Int?
    var light: String?
    var board: String?
    var scenarios: [Scenario]?

    var isRunning: Bool { t != nil }
    var hhmm: String { t.map { String($0.dropFirst(11).prefix(5)) } ?? "–" }
}

struct Scenario: Codable, Equatable, Identifiable, Hashable {
    let id: String
    let title: String
    let subtitle: String
}

struct Story: Codable, Equatable, Identifiable {
    struct Part: Codable, Equatable { let kind: String; let label: String }
    let id: String
    let t: String
    let kind: String
    let caption: String
    let detail: String
    let severity: String
    let cause: Part
    let effect: Part
    let push: String?
    let phone_screen: String?

    var hhmm: String { String(t.dropFirst(11).prefix(5)) }
    /// "THE SUN IS SHINING ► SO THE CAR IS CHARGING" -> "The sun is shining → so the car is charging"
    var sentence: String {
        let s = caption.replacingOccurrences(of: " ► ", with: " → ").lowercased()
        return s.prefix(1).uppercased() + s.dropFirst()
    }
}

struct StreamMessage: Decodable {
    let type: String
    let frame: LiveFrame?
    let story: Story?
    let stories: [Story]?
}

struct TodayItem: Codable, Equatable, Identifiable {
    let id: String
    let title: String
    let subtitle: String
    let icon: String
    let time: String
    let kind: String          // manual_task | auto | info
    let saves: Double
    let deep_link: String
    var hhmm: String { time.contains("T") ? String(time.dropFirst(11).prefix(5)) : time }

    /// Keeps the actual instruction (including timer delays) without repeating the appliance name.
    var instruction: String {
        if let range = title.range(of: " timer to ") { return "Set timer to " + title[range.upperBound...] }
        if let range = title.range(of: ": Startzeit auf ") { return "Timer auf " + title[range.upperBound...] }
        if kind == "manual_task" { return tr("Starten um ", "Start at ") + hhmm }
        return tr("Startet ", "Starts ") + hhmm
    }
}

struct Today: Codable, Equatable {
    struct Segment: Codable, Equatable, Hashable { let kind: String; let start: String; let end: String; let label: String }
    struct Timeline: Codable, Equatable { let from: String; let to: String; let segments: [Segment] }
    struct Chip: Codable, Equatable, Hashable { let icon: String; let text: String }
    struct Savings: Codable, Equatable { let so_far: Double; let so_far_text: String; let expected: Double; let expected_text: String }

    let ready: Bool
    var now: String?
    var phase: String?
    var sun_position: Double?
    var headline: String?
    var sublines: [String]?
    var timeline: Timeline?
    var items: [TodayItem]?
    var info: [TodayItem]?
    var chips: [Chip]?
    var savings: Savings?
    var currency: String?
}

struct Week: Codable, Equatable {
    struct Day: Codable, Equatable, Identifiable {
        let date: String; let weekday: String; let known: Bool
        let sun_score: Int?; let best_window: String?; let big_laundry_day: Bool?
        var id: String { date }
    }
    let ready: Bool
    var days: [Day]?
    var headline: String?
}

struct Savings: Codable, Equatable {
    struct Day: Codable, Equatable, Identifiable {
        let date: String; let saved: Double
        var id: String { date }
    }
    struct Finished: Codable, Equatable, Identifiable {
        let date: String; let scenario: String?; let saved: Double
        var id: String { date + (scenario ?? "") + String(saved) }
    }
    struct Win: Codable, Equatable { let date: String; let saved: Double }
    let ready: Bool
    var total: Double?
    var total_text: String?
    var days: [Day]?
    var sunshine_used_share: Int?
    var sunshine_used_text: String?
    var biggest_win: Win?
    var finished_days: [Finished]?
}

struct DemoState: Decodable {
    let frame: LiveFrame
    let stories: [Story]
    let scenarios: [Scenario]
}
