import Foundation
import UserNotifications

@MainActor
enum Reminders {
    static func permission() async throws -> Bool {
        try await UNUserNotificationCenter.current().requestAuthorization(options: [.alert, .sound, .badge])
    }
    static func schedule(id: String, title: String, body: String, date: Date, link: String) async throws {
        guard try await permission() else { throw ReminderError.disabled }
        let content = UNMutableNotificationContent()
        content.title = title; content.body = body; content.sound = .default
        content.userInfo = ["deep_link": link]
        let trigger = UNCalendarNotificationTrigger(dateMatching: Calendar.current.dateComponents([.year, .month, .day, .hour, .minute], from: date), repeats: false)
        try await UNUserNotificationCenter.current().add(UNNotificationRequest(identifier: id, content: content, trigger: trigger))
    }
    static func nextTime(_ time: String, weekday: Int? = nil) -> Date {
        let minutes = Int(TimelineGeometry.minutes(time))
        var parts = DateComponents(); parts.hour = minutes / 60; parts.minute = minutes % 60; parts.weekday = weekday
        return Calendar.current.nextDate(after: Date(), matching: parts, matchingPolicy: .nextTime) ?? Date().addingTimeInterval(86400)
    }
    enum ReminderError: LocalizedError {
        case disabled
        var errorDescription: String? { tr("Erlaube Mitteilungen in den iPhone-Einstellungen.", "Allow notifications in iPhone Settings to receive reminders.") }
    }
}
