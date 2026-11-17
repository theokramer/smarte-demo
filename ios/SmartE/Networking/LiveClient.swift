import Foundation

/// The live stream (`WS /v1/homes/{id}/live`): a LiveFrame about twice a second plus StoryEvents.
/// Reconnects with backoff (1, 2, 4 … 10 s) when the backend restarts or the network drops.
final class LiveClient {
    var onMessage: ((StreamMessage) -> Void)?
    var onConnected: ((Bool) -> Void)?

    private var url: URL
    private var task: URLSessionWebSocketTask?
    private let session = URLSession(configuration: .default)
    private var backoff: TimeInterval = 1
    private var stopped = false

    init(url: URL) { self.url = url }

    func connect(to newURL: URL? = nil) {
        if let newURL { url = newURL }
        stopped = false
        task?.cancel(with: .goingAway, reason: nil)
        let t = session.webSocketTask(with: url)
        task = t
        t.resume()
        receive(on: t)
    }

    func stop() {
        stopped = true
        task?.cancel(with: .goingAway, reason: nil)
    }

    private func receive(on t: URLSessionWebSocketTask) {
        t.receive { [weak self] result in
            guard let self, t === self.task else { return }
            switch result {
            case .success(let msg):
                self.backoff = 1
                var data: Data?
                switch msg {
                case .string(let s): data = s.data(using: .utf8)
                case .data(let d): data = d
                @unknown default: data = nil
                }
                if let data, let m = try? JSONDecoder().decode(StreamMessage.self, from: data) {
                    DispatchQueue.main.async {
                        self.onConnected?(true)
                        self.onMessage?(m)
                    }
                }
                self.receive(on: t)
            case .failure:
                DispatchQueue.main.async { self.onConnected?(false) }
                guard !self.stopped else { return }
                let wait = self.backoff
                self.backoff = min(10, self.backoff * 2)
                DispatchQueue.main.asyncAfter(deadline: .now() + wait) { [weak self] in
                    guard let self, !self.stopped else { return }
                    self.connect()
                }
            }
        }
    }
}
