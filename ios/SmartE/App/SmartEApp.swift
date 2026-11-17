import SwiftUI
import UserNotifications

@main
struct SmartEApp: App {
    @UIApplicationDelegateAdaptor(AppDelegate.self) private var delegate
    @State private var store = AppStore()

    var body: some Scene {
        WindowGroup {
            RootView()
                .environment(store)
                .onAppear {
                    delegate.store = store
                    store.start()
                }
                .onOpenURL { store.open($0) }
        }
    }
}

/// Notifications: ask once, show them while the app is open, follow their deep link when tapped.
final class AppDelegate: NSObject, UIApplicationDelegate, UNUserNotificationCenterDelegate {
    weak var store: AppStore?

    func application(_ application: UIApplication,
                     didFinishLaunchingWithOptions launchOptions: [UIApplication.LaunchOptionsKey: Any]? = nil) -> Bool {
        let center = UNUserNotificationCenter.current()
        center.delegate = self
        center.requestAuthorization(options: [.alert, .sound, .badge]) { granted, _ in
            if granted { DispatchQueue.main.async { application.registerForRemoteNotifications() } }
        }
        return true
    }

    func application(_ application: UIApplication, didRegisterForRemoteNotificationsWithDeviceToken deviceToken: Data) {
        let token = deviceToken.map { String(format: "%02x", $0) }.joined()
        Task { @MainActor in self.store?.registerPushToken(token) }
    }

    func userNotificationCenter(_ center: UNUserNotificationCenter, willPresent notification: UNNotification,
                                withCompletionHandler completionHandler: @escaping (UNNotificationPresentationOptions) -> Void) {
        completionHandler([.banner, .sound, .list])
    }

    func userNotificationCenter(_ center: UNUserNotificationCenter, didReceive response: UNNotificationResponse,
                                withCompletionHandler completionHandler: @escaping () -> Void) {
        if let link = response.notification.request.content.userInfo["deep_link"] as? String, let url = URL(string: link) {
            Task { @MainActor in self.store?.open(url) }
        }
        completionHandler()
    }
}

struct RootView: View {
    @Environment(AppStore.self) private var store

    var body: some View {
        @Bindable var store = store
        TabView(selection: $store.tab) {
            TodayView()
                .tabItem { Label("Heute", systemImage: "sun.max") }
                .tag(AppStore.Tab.today)
            WeekView()
                .tabItem { Label("Woche", systemImage: "calendar") }
                .tag(AppStore.Tab.week)
            SavingsView()
                .tabItem { Label("Ersparnis", systemImage: "eurosign.circle") }
                .tag(AppStore.Tab.savings)
        }
        .tint(Theme.green)
        .sheet(isPresented: $store.showDemo) { DemoPanel().environment(store) }
    }
}
