import SwiftUI
import UserNotifications

@main
struct SmartEApp: App {
    @UIApplicationDelegateAdaptor(AppDelegate.self) private var delegate
    @State private var store = AppStore()

    init() {
        let appearance = UITabBarAppearance()
        appearance.configureWithOpaqueBackground()
        appearance.backgroundColor = UIColor(Theme.card)
        appearance.shadowColor = UIColor(Theme.line)
        appearance.stackedLayoutAppearance.normal.iconColor = UIColor(Theme.muted)
        appearance.stackedLayoutAppearance.normal.titleTextAttributes = [.foregroundColor: UIColor(Theme.muted), .font: UIFont(name: "Inter-Regular", size: 11) ?? UIFont.systemFont(ofSize: 11)]
        appearance.stackedLayoutAppearance.selected.iconColor = UIColor(Theme.green)
        appearance.stackedLayoutAppearance.selected.titleTextAttributes = [.foregroundColor: UIColor(Theme.green), .font: UIFont(name: "Inter-SemiBold", size: 11) ?? UIFont.systemFont(ofSize: 11, weight: .semibold)]
        UITabBar.appearance().standardAppearance = appearance
        UITabBar.appearance().scrollEdgeAppearance = appearance
    }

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

/// Ask for notification permission only when the user enables it during setup or requests a reminder.
final class AppDelegate: NSObject, UIApplicationDelegate, UNUserNotificationCenterDelegate {
    weak var store: AppStore?

    func application(_ application: UIApplication,
                     didFinishLaunchingWithOptions launchOptions: [UIApplication.LaunchOptionsKey: Any]? = nil) -> Bool {
        let center = UNUserNotificationCenter.current()
        center.delegate = self
        center.getNotificationSettings { settings in
            if settings.authorizationStatus == .authorized { DispatchQueue.main.async { application.registerForRemoteNotifications() } }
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
        Group {
            if store.hasOnboarded || ProcessInfo.processInfo.arguments.contains("-skipOnboarding") {
                TabView(selection: $store.tab) {
                    TodayView().tabItem { Label(tr("Heute", "Today"), image: "86-408-imgFrame") }.tag(AppStore.Tab.today)
                    WeekView().tabItem { Label(tr("Woche", "Week"), image: "86-408-imgFrame1") }.tag(AppStore.Tab.week)
                    SavingsView().tabItem { Label(tr("Ersparnis", "Savings"), image: "86-408-imgFrame2") }.tag(AppStore.Tab.savings)
                }
            } else { SetupView() }
        }
        .tint(Theme.green)
        .preferredColorScheme(.light)
        .sheet(isPresented: $store.showDemo) { DemoPanel().environment(store) }
        .sheet(isPresented: $store.showSettings) { SettingsView().environment(store) }
    }
}
