import Foundation

/// REST calls to the SmartE backend (demo mode: http://localhost:8000, demo token).
final class APIClient {
    enum APIError: LocalizedError {
        case http(Int, String)
        var errorDescription: String? {
            switch self { case .http(let code, let text): return "HTTP \(code): \(text)" }
        }
    }

    var baseURL: URL
    private var token: String?
    private(set) var homeID = "demo"
    private let session: URLSession

    init(baseURL: URL) {
        self.baseURL = baseURL
        let cfg = URLSessionConfiguration.default
        cfg.timeoutIntervalForRequest = 8
        session = URLSession(configuration: cfg)
    }

    static var language: String {
        (Locale.preferredLanguages.first ?? "de").hasPrefix("en") ? "en" : "de"
    }

    func signInDemo() async throws {
        struct Auth: Decodable { let token: String; let home_id: String }
        let a: Auth = try await send("POST", "/v1/auth/demo", authed: false)
        token = a.token
        homeID = a.home_id
    }

    func today() async throws -> Today { try await get("/v1/homes/\(homeID)/today?lang=\(Self.language)") }
    func week() async throws -> Week { try await get("/v1/homes/\(homeID)/week?lang=\(Self.language)") }
    func savings() async throws -> Savings { try await get("/v1/homes/\(homeID)/savings?lang=\(Self.language)") }
    func demoState() async throws -> DemoState { try await send("GET", "/v1/demo/state", authed: false) }

    @discardableResult
    func control(_ action: String, _ value: Any? = nil) async throws -> LiveFrame {
        var body: [String: Any] = ["action": action]
        if let value { body["value"] = value }
        return try await send("POST", "/v1/demo/control", body: body, authed: false)
    }

    func markItem(_ id: String, _ what: String) async throws {
        struct Ack: Decodable { let id: String }
        let _: Ack = try await send("POST", "/v1/plan-items/\(id)/\(what)")
    }

    func registerPushToken(_ token: String) async throws {
        struct OK: Decodable { let ok: Bool }
        let _: OK = try await send("POST", "/v1/push-tokens", body: ["token": token, "platform": "ios"])
    }

    /// Saves setup to the existing demo home. The live demo continues to use its scenario's inputs.
    func savePreferences(_ p: HomePreferences) async throws {
        struct Saved: Decodable {}
        let _: Saved = try await send("PUT", "/v1/homes/\(homeID)/solar", body: ["panels": p.panels, "kw": Double(p.panels) * 0.4, "direction": p.direction])
        let _: Saved = try await send("PUT", "/v1/homes/\(homeID)/solar/install-date", body: ["install_date": p.installDate])
        let _: Saved = try await send("PUT", "/v1/homes/\(homeID)/tariff/price-type", body: ["price_type": p.priceType])
        let appliances: [[String: Any]] = p.orderedAppliances.map { kind in
            var details: [String: Any] = [:]
            if kind == "ev" { details = ["model": p.carModel, "bidirectional": p.bidirectional] }
            if kind == "battery" { details = ["model": p.batteryModel] }
            return ["kind": kind, "start": p.smart.contains(kind) ? "smart" : "manual", "details": details]
        }
        let _: Saved = try await send("PUT", "/v1/homes/\(homeID)/appliances", body: ["appliances": appliances])
        let _: Saved = try await send("PUT", "/v1/homes/\(homeID)/routine", body: ["pattern": p.routine, "leave": p.leave, "back": p.back, "quiet_hours": p.quietStart + "-" + p.quietEnd])
        let _: Saved = try await send("PUT", "/v1/homes/\(homeID)/notifications", body: ["morning_plan": p.morning, "enabled": p.notifications ? ["morning_plan", "start_now"] : []])
    }

    // MARK: - plumbing

    private func get<T: Decodable>(_ path: String) async throws -> T { try await send("GET", path) }

    private func send<T: Decodable>(_ method: String, _ path: String, body: [String: Any]? = nil,
                                    authed: Bool = true) async throws -> T {
        if authed && token == nil { try await signInDemo() }
        guard let url = URL(string: path, relativeTo: baseURL) else { throw URLError(.badURL) }
        var req = URLRequest(url: url)
        req.httpMethod = method
        if let token, authed { req.setValue("Bearer \(token)", forHTTPHeaderField: "Authorization") }
        if let body {
            req.setValue("application/json", forHTTPHeaderField: "Content-Type")
            req.httpBody = try JSONSerialization.data(withJSONObject: body)
        }
        let (data, resp) = try await session.data(for: req)
        let code = (resp as? HTTPURLResponse)?.statusCode ?? 0
        guard (200..<300).contains(code) else {
            let text = (try? JSONDecoder().decode([String: String].self, from: data))?["detail"]
                ?? String(data: data, encoding: .utf8) ?? ""
            throw APIError.http(code, text)
        }
        return try JSONDecoder().decode(T.self, from: data)
    }
}
