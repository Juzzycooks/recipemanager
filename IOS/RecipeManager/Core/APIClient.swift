import Foundation

enum APIError: LocalizedError {
    case unauthorized
    case server(status: Int, code: String, message: String)
    case invalidServer
    case network(Error)
    case decoding(Error)

    /// True when the request failed because there is no usable connection (not because the server said no).
    var isOffline: Bool {
        guard case .network(let error) = self, let url = error as? URLError else { return false }
        switch url.code {
        case .notConnectedToInternet, .networkConnectionLost, .timedOut, .cannotConnectToHost,
             .cannotFindHost, .dataNotAllowed, .internationalRoamingOff, .dnsLookupFailed:
            return true
        default:
            return false
        }
    }

    /// The server's error code (`mfa_required`, `rate_limited`, ...), if it sent one.
    var code: String? {
        if case .server(_, let code, _) = self { return code }
        return nil
    }

    var errorDescription: String? {
        switch self {
        case .unauthorized: "You've been signed out. Sign in again."
        case .server(_, _, let message): message
        case .invalidServer: "That doesn't look like a server address."
        case .network(let error):
            isOffline ? "You're offline. Connect to the internet and try again."
                      : "Couldn't reach the server. \(error.localizedDescription)"
        case .decoding: "The server sent something the app didn't understand. Is it up to date?"
        }
    }
}

/// Optional storage behind the client: remembers GET responses, can rebuild some from a local copy of the library,
/// and is told whether the server could be reached. The app supplies one; the Share extension doesn't.
protocol ResponseCaching: Sendable {
    func store(_ data: Data, for url: URL) async
    func cached(for url: URL) async -> Data?
    /// A response built locally (e.g. the recipe list from the offline library), or nil.
    func generated(path: String, query: [String: String]) async -> Data?
    func reachability(_ reachable: Bool) async
    /// True while the app already knows the server can't be reached, so requests can skip the wait.
    func isOffline() async -> Bool
}

extension ResponseCaching {
    func isOffline() async -> Bool { false }
}

/// Thin wrapper over URLSession for the `/api/v1` JSON API (see API.md).
struct APIClient: Sendable {
    let baseURL: URL
    var token: String?
    var cache: (any ResponseCaching)?

    init(baseURL: URL, token: String?, cache: (any ResponseCaching)? = nil) {
        self.baseURL = baseURL; self.token = token; self.cache = cache
    }

    struct Empty: Decodable, Sendable {}
    private struct Envelope: Decodable { struct Inner: Decodable { let code: String; let message: String }; let error: Inner }

    static let decoder: JSONDecoder = {
        let d = JSONDecoder()
        d.keyDecodingStrategy = .convertFromSnakeCase
        d.dateDecodingStrategy = .custom { decoder in
            let text = try decoder.singleValueContainer().decode(String.self)
            if let date = DateParsing.parse(text) { return date }
            throw DecodingError.dataCorrupted(.init(codingPath: decoder.codingPath, debugDescription: "Bad date \(text)"))
        }
        return d
    }()

    static let encoder: JSONEncoder = {
        let e = JSONEncoder()
        e.keyEncodingStrategy = .convertToSnakeCase
        e.dateEncodingStrategy = .custom { date, encoder in
            var container = encoder.singleValueContainer()
            try container.encode(DateParsing.format(date))
        }
        return e
    }()

    // MARK: Requests

    func get<T: Decodable & Sendable>(_ path: String, query: [String: String] = [:]) async throws -> T {
        let request = try makeRequest("GET", path, query: query)
        do {
            let data = try await perform(request)
            if let cache, let url = request.url { await cache.store(data, for: url) }
            return try decode(data)
        } catch let error as APIError where error.isOffline {
            // No connection: answer from what we saved earlier (prefer the local library for lists and recipes).
            if let cache {
                if let built = await cache.generated(path: path, query: query) { return try decode(built) }
                if let url = request.url, let saved = await cache.cached(for: url) { return try decode(saved) }
            }
            throw error
        }
    }

    func send<T: Decodable & Sendable>(_ method: String, _ path: String, body: (any Encodable & Sendable)? = nil) async throws -> T {
        try decode(try await data(method, path, query: [:], body: body))
    }

    func send(_ method: String, _ path: String, body: (any Encodable & Sendable)? = nil, query: [String: String] = [:]) async throws {
        _ = try await data(method, path, query: query, body: body)
    }

    /// The raw response body (empty for a 204), for answers whose shape depends on the server's age.
    func sendRaw(_ method: String, _ path: String, body: (any Encodable & Sendable)? = nil) async throws -> Data {
        try await data(method, path, query: [:], body: body)
    }

    struct UploadFile: Sendable { let filename: String; let mime: String; let data: Data }

    /// Multipart upload of one or more files under the same field name (pictures, photo import).
    func upload<T: Decodable & Sendable>(_ method: String, _ path: String, field: String, files: [UploadFile],
                                        fields: [String: String] = [:]) async throws -> T {
        let boundary = "rm-\(UUID().uuidString)"
        var body = Data()
        for (key, value) in fields {
            body.append("--\(boundary)\r\nContent-Disposition: form-data; name=\"\(key)\"\r\n\r\n\(value)\r\n")
        }
        for file in files {
            body.append("--\(boundary)\r\nContent-Disposition: form-data; name=\"\(field)\"; filename=\"\(file.filename)\"\r\nContent-Type: \(file.mime)\r\n\r\n")
            body.append(file.data)
            body.append("\r\n")
        }
        body.append("--\(boundary)--\r\n")
        var request = try makeRequest(method, path, query: [:])
        request.setValue("multipart/form-data; boundary=\(boundary)", forHTTPHeaderField: "Content-Type")
        request.httpBody = body
        return try decode(try await perform(request))
    }

    /// The URL a request to `path` would use (also the cache key for its response).
    func url(_ path: String, query: [String: String] = [:]) -> URL? {
        try? makeRequest("GET", path, query: query).url
    }

    /// Cheap reachability probe that never falls back to cached data.
    func ping() async -> Bool {
        guard let request = try? makeRequest("GET", "/site", query: [:]) else { return false }
        return (try? await perform(request, probing: true)) != nil
    }

    // MARK: Plumbing

    private func makeRequest(_ method: String, _ path: String, query: [String: String]) throws -> URLRequest {
        guard var components = URLComponents(url: baseURL, resolvingAgainstBaseURL: false) else { throw APIError.invalidServer }
        let prefix = components.path.hasSuffix("/") ? String(components.path.dropLast()) : components.path
        components.path = prefix + "/api/v1" + path
        if !query.isEmpty { components.queryItems = query.sorted { $0.key < $1.key }.map { URLQueryItem(name: $0.key, value: $0.value) } }
        guard let url = components.url else { throw APIError.invalidServer }
        var request = URLRequest(url: url, timeoutInterval: 30)
        request.httpMethod = method
        request.setValue("application/json", forHTTPHeaderField: "Accept")
        if let token { request.setValue("Bearer \(token)", forHTTPHeaderField: "Authorization") }
        return request
    }

    private func data(_ method: String, _ path: String, query: [String: String], body: (any Encodable & Sendable)?) async throws -> Data {
        var request = try makeRequest(method, path, query: query)
        if let body {
            request.httpBody = try Self.encoder.encode(body)
            request.setValue("application/json", forHTTPHeaderField: "Content-Type")
        }
        return try await perform(request)
    }

    private func perform(_ request: URLRequest, probing: Bool = false) async throws -> Data {
        // Known offline: fail at once (callers answer from the local copy or queue the change) instead of waiting out a timeout.
        if !probing, let cache, await cache.isOffline() { throw APIError.network(URLError(.notConnectedToInternet)) }
        let data: Data, response: URLResponse
        do {
            do { (data, response) = try await URLSession.shared.data(for: request) }
            catch let error as URLError where request.httpMethod == "GET" && Self.isTransient(error) {
                // A connection that went stale while the app was in the background fails once; a second try is clean.
                try await Task.sleep(for: .milliseconds(600))
                (data, response) = try await URLSession.shared.data(for: request)
            }
        } catch {
            // A reload superseding this request (or the view going away) is not a failure worth an alert.
            if error is CancellationError || (error as? URLError)?.code == .cancelled { throw CancellationError() }
            let failure = APIError.network(error)
            if failure.isOffline { await cache?.reachability(false) }
            throw failure
        }
        guard let http = response as? HTTPURLResponse else { throw APIError.invalidServer }
        await cache?.reachability(true)
        guard (200..<300).contains(http.statusCode) else { throw Self.error(status: http.statusCode, body: data) }
        return data
    }

    /// 401s that answer a sign-in attempt rather than meaning the token is gone: they reach the sign-in screen
    /// instead of signing the user out.
    static let signInCodes: Set<String> = ["invalid_credentials", "mfa_required", "invalid_mfa_code"]

    /// The error for a non-2xx response. Any other 401 means the token is no longer valid (expired, revoked by a
    /// password reset or by turning on two-step sign-in, or signed out elsewhere); `Session.run` treats it as signed out.
    static func error(status: Int, body: Data) -> APIError {
        let env = try? decoder.decode(Envelope.self, from: body)
        if status == 401, !signInCodes.contains(env?.error.code ?? "") { return .unauthorized }
        return .server(status: status, code: env?.error.code ?? "error",
                       message: env?.error.message ?? "The server answered with an error (\(status)).")
    }

    private static func isTransient(_ error: URLError) -> Bool {
        [.networkConnectionLost, .notConnectedToInternet, .cannotConnectToHost, .timedOut, .secureConnectionFailed].contains(error.code)
    }

    func decode<T: Decodable>(_ data: Data) throws -> T {
        if T.self == Empty.self || data.isEmpty, let empty = Empty() as? T { return empty }
        do { return try Self.decoder.decode(T.self, from: HTMLEntities.clean(data)) }
        catch { throw APIError.decoding(error) }
    }

    /// Resolves the API's image paths (`/admin/uploads/x.jpg`) against the server; absolute links pass through.
    func resolve(_ path: String) -> URL? {
        guard !path.isEmpty else { return nil }
        if path.hasPrefix("http") { return URL(string: path) }
        return URL(string: path, relativeTo: baseURL)?.absoluteURL
    }
}

enum DateParsing {
    static func format(_ date: Date) -> String {
        let f = ISO8601DateFormatter()
        f.formatOptions = [.withInternetDateTime, .withFractionalSeconds]
        return f.string(from: date)
    }

    // ISO8601DateFormatter isn't Sendable; formatters are created per call (cheap enough for JSON decoding of pages).
    static func parse(_ text: String) -> Date? {
        let withFraction = ISO8601DateFormatter()
        withFraction.formatOptions = [.withInternetDateTime, .withFractionalSeconds]
        if let d = withFraction.date(from: text) { return d }
        let plain = ISO8601DateFormatter()
        plain.formatOptions = [.withInternetDateTime]
        if let d = plain.date(from: text) { return d }
        // Python emits 6 fractional digits; trim to 3 for the formatter
        if let dot = text.firstIndex(of: "."), let end = text[dot...].firstIndex(where: { $0 == "+" || $0 == "Z" || $0 == "-" }) {
            let fraction = text[text.index(after: dot)..<end]
            let trimmed = text[..<dot] + "." + fraction.prefix(3) + text[end...]
            return withFraction.date(from: String(trimmed))
        }
        return nil
    }
}

private extension Data {
    mutating func append(_ string: String) { append(Data(string.utf8)) }
}
