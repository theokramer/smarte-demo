import Foundation
import Observation

/// Everything the screens show, kept up to date from the live stream.
@MainActor
@Observable
final class AppStore {
    enum Tab: Hashable { case today, week, savings }

    var tab: Tab = .today
    var frame = LiveFrame()
    var stories: [Story] = []
    var today: Today?
    var week: Week?
    var savings: Savings?
    var scenarios: [Scenario] = []
    var connected = false
    var lastError: String?
    var busy = false
    var showDemo = false
    var showSettings = false
    var hasOnboarded = UserDefaults.standard.bool(forKey: "hasOnboarded") {
        didSet { UserDefaults.standard.set(hasOnboarded, forKey: "hasOnboarded") }
    }
    var preferences: HomePreferences = {
        guard let data = UserDefaults.standard.data(forKey: "homePreferences"),
              let saved = try? JSONDecoder().decode(HomePreferences.self, from: data) else { return HomePreferences() }
        return saved
    }() {
        didSet { if let data = try? JSONEncoder().encode(preferences) { UserDefaults.standard.set(data, forKey: "homePreferences") } }
    }
    var completedItems: Set<String> = []
    var remindedItems: Set<String> = []
    var markingItems: Set<String> = []
    var planApproved = false
    var actionError: String?
    var highlightItem: String?

    var serverURL: String {
        didSet {
            UserDefaults.standard.set(serverURL, forKey: "server")
            reconnect()
        }
    }

    @ObservationIgnored private var api: APIClient
    @ObservationIgnored private var live: LiveClient
    @ObservationIgnored private var lastTodayFetch = Date.distantPast
    @ObservationIgnored private var todayTask: Task<Void, Never>?
    @ObservationIgnored private var lastScenario: String?
    @ObservationIgnored private var planDay: String?
    @ObservationIgnored private var started = false

    init() {
        let url = UserDefaults.standard.string(forKey: "server") ?? "http://localhost:8000"
        serverURL = url
        let base = URL(string: url) ?? URL(string: "http://localhost:8000")!
        api = APIClient(baseURL: base)
        live = LiveClient(url: Self.liveURL(base))
        live.onMessage = { [weak self] m in self?.handle(m) }
        live.onConnected = { [weak self] ok in self?.connected = ok }
    }

    static func liveURL(_ base: URL) -> URL {
        var c = URLComponents(url: base, resolvingAgainstBaseURL: false)!
        c.scheme = (c.scheme == "https") ? "wss" : "ws"
        c.path = "/v1/homes/demo/live"
        c.query = "client=phone"
        return c.url!
    }

    func start() {
        guard !started else { return }
        started = true
        live.connect()
        Task { await loadScenarios() }
    }

    func reconnect() {
        guard let base = URL(string: serverURL) else { return }
        api = APIClient(baseURL: base)
        live.connect(to: Self.liveURL(base))
        Task { await loadScenarios() }
    }

    // MARK: - live stream

    private func handle(_ m: StreamMessage) {
        if let f = m.frame {
            let key = (f.scenario ?? "") + String((f.t ?? "").prefix(10))
            if key != planDay { resetPlan(); planDay = key }
            if f.scenario != lastScenario { stories = []; lastScenario = f.scenario; week = nil; savings = nil }
            frame = f
            if let s = f.scenarios, !s.isEmpty { scenarios = s }
            refreshTodaySoon()
        }
        if let s = m.stories { stories = Array(s.reversed()) }
        if let s = m.story {
            stories.insert(s, at: 0)
            if stories.count > 30 { stories.removeLast() }
            if s.kind == "end_of_day" { Task { await loadSavings() } }
        }
    }

    private func refreshTodaySoon() {
        guard frame.isRunning, todayTask == nil, Date().timeIntervalSince(lastTodayFetch) > 1.5 else { return }
        lastTodayFetch = Date()
        todayTask = Task { [weak self] in
            await self?.loadToday()
            self?.todayTask = nil
        }
    }

    // MARK: - loading

    func loadToday() async {
        do { today = try await api.today(); lastError = nil } catch { note(error) }
    }

    func loadWeek() async {
        do { week = try await api.week() } catch { note(error) }
    }

    func loadSavings() async {
        do { savings = try await api.savings() } catch { note(error) }
    }

    func loadScenarios() async {
        do {
            let s = try await api.demoState()
            scenarios = s.scenarios
            frame = s.frame
            if stories.isEmpty { stories = s.stories.reversed() }
            lastError = nil
        } catch { note(error) }
    }

    private func note(_ error: Error) {
        if let e = error as? APIClient.APIError, case .http(409, _) = e { return }
        if let e = error as? APIClient.APIError, case .http(_, let text) = e, text.contains("no day") { return }
        lastError = error.localizedDescription
    }

    // MARK: - demo controls

    @discardableResult
    func control(_ action: String, _ value: Any? = nil) async -> Bool {
        guard !busy else { return false }
        busy = true
        defer { busy = false }
        do {
            frame = try await api.control(action, value)
            lastError = nil
            if action == "start" || action == "reset" { resetPlan(); stories = []; today = nil; lastTodayFetch = .distantPast }
            lastTodayFetch = .distantPast
            refreshTodaySoon()
            return true
        } catch {
            lastError = error.localizedDescription
            return false
        }
    }

    @discardableResult
    func startDay(_ id: String) async -> Bool {
        let success = await control("start", id)
        if success { tab = .today }
        return success
    }

    @discardableResult
    func mark(_ item: TodayItem, _ what: String) async -> Bool {
        guard !markingItems.contains(item.id) else { return false }
        markingItems.insert(item.id)
        defer { markingItems.remove(item.id) }
        do {
            if what == "remind" {
                try await Reminders.schedule(id: item.id, title: "SmartE", body: item.title + ". " + item.subtitle,
                    date: Reminders.nextTime(item.hhmm), link: item.deep_link)
            }
            try await api.markItem(item.id, what)
            if what == "done" { completedItems.insert(item.id) } else { remindedItems.insert(item.id) }
            actionError = nil
            return true
        } catch { actionError = error.localizedDescription; return false }
    }

    func approvePlan() async {
        for item in today?.items ?? [] where item.kind == "manual_task" && !completedItems.contains(item.id) {
            guard await mark(item, "done") else { return }
        }
        planApproved = true
    }

    private func resetPlan() {
        completedItems = []; remindedItems = []; markingItems = []; planApproved = false; actionError = nil
    }

    func savePreferences() async -> Bool {
        guard preferences.isValid, !busy else { return false }
        busy = true
        defer { busy = false }
        do { try await api.savePreferences(preferences); actionError = nil; return true }
        catch { actionError = error.localizedDescription; return false }
    }

    func registerPushToken(_ token: String) {
        Task { try? await api.registerPushToken(token) }
    }

    // MARK: - deep links (smarte://today, smarte://today/washer, smarte://week, smarte://savings, smarte://demo/start/<day>)

    func open(_ url: URL) {
        guard url.scheme == "smarte" else { return }
        switch url.host {
        case "demo":                                     // smarte://demo/start/sunny — the same as tapping Start
            let parts = url.pathComponents.filter { $0 != "/" }
            if parts.first == "start" { Task { await startDay(parts.count > 1 ? parts[1] : "sunny") } }
            else { showDemo = true }
        case "week": tab = .week
        case "savings": tab = .savings
        default:
            tab = .today
            let item = url.pathComponents.dropFirst().first
            highlightItem = item.map { "job-\($0)" }
        }
    }
}
