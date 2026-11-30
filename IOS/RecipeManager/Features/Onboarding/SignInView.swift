import SwiftUI

struct SignInView: View {
    @Environment(Session.self) private var session
    @State private var server = ""
    @State private var username = ""
    /// Kept only in this view's memory, also through the code step; never saved.
    @State private var password = ""
    @State private var isWorking = false
    /// Problems shown under the field they belong to; `error` is for anything that isn't about one field.
    @State private var serverProblem: String?
    @State private var credentialsProblem: String?
    @State private var error: String?
    @FocusState private var focus: Field?
    private enum Field { case server, username, password, code, recoveryCode }

    // Two-step sign-in: shown after the server answers `mfa_required` to a correct password.
    private enum Step { case password, code }
    @State private var step = Step.password
    @State private var code = ""
    @State private var recoveryCode = ""
    @State private var useRecoveryCode = false
    @State private var codeProblem: String?

    var body: some View {
        VerticalScroll {
            Group {
                switch step {
                case .password: passwordStep
                case .code: codeStep
                }
            }
            .screenPadding().padding(.top, Spacing.m).frame(maxWidth: 520)
        }
        .frame(maxWidth: .infinity)
        .background(AppColors.background)
        .scrollDismissesKeyboard(.interactively)
        .onAppear { if server.isEmpty { server = session.lastServer } }
        .onChange(of: focus) { old, _ in if old == .server { checkServer() } }
        .onChange(of: server) { serverProblem = nil }
        .onChange(of: username) { credentialsProblem = nil }
        .onChange(of: password) { credentialsProblem = nil }
        .onChange(of: code) { _, new in codeChanged(new) }
        .onChange(of: recoveryCode) { _, new in if !new.isEmpty { codeProblem = nil } }
    }

    // MARK: Step 1: server, username and password

    private var passwordStep: some View {
        VStack(alignment: .leading, spacing: Spacing.xl) {
            VStack(alignment: .leading, spacing: Spacing.xs) {
                Text("Sign in").font(AppTypography.largeTitle).foregroundStyle(AppColors.textPrimary)
                Text("Connect to your Spoonmate server.").foregroundStyle(AppColors.textSecondary)
                Text("Spoonmate works with a server you run yourself, so your recipes stay yours.")
                    .font(.footnote).foregroundStyle(AppColors.textSecondary)
                if let help = URL(string: "https://github.com/Juzzycooks/recipemanager#quick-start") {
                    Link("New here? See how to set one up", destination: help).font(.footnote.weight(.medium))
                }
            }
            VStack(alignment: .leading, spacing: Spacing.m) {
                field("Server address", problem: serverProblem,
                      hint: serverProblem == nil ? "The address you open Spoonmate at in a browser." : nil) {
                    TextField("Server address", text: $server, prompt: Text("recipes.example.com"))
                        .textContentType(.URL).keyboardType(.URL).focused($focus, equals: .server)
                        .accessibilityIdentifier("signIn.server")
                        .submitLabel(.next).onSubmit { checkServer(); focus = .username }
                }
                field("Username", problem: nil, hint: nil) {
                    TextField("Username", text: $username)
                        .textContentType(.username).focused($focus, equals: .username)
                        .accessibilityIdentifier("signIn.username")
                        .submitLabel(.next).onSubmit { focus = .password }
                }
                field("Password", problem: credentialsProblem, hint: nil) {
                    SecureField("Password", text: $password)
                        .textContentType(.password).focused($focus, equals: .password)
                        .accessibilityIdentifier("signIn.password")
                        .submitLabel(.go).onSubmit(signIn)
                }
            }
            errorText
            PrimaryButton(title: "Sign in", isLoading: isWorking, action: signIn)
                .accessibilityIdentifier("signIn.submit")
                .disabled(server.isEmpty || username.isEmpty || password.isEmpty)
                .opacity(server.isEmpty || username.isEmpty || password.isEmpty ? 0.5 : 1)
        }
    }

    // MARK: Step 2: the authenticator or recovery code

    private var codeStep: some View {
        VStack(alignment: .leading, spacing: Spacing.xl) {
            Button(action: backToPassword) {
                Label("Back", systemImage: "chevron.left").font(.body.weight(.medium))
                    .frame(minHeight: Size.tap).contentShape(Rectangle())
            }
            .accessibilityHint("Returns to your username and password.")
            .accessibilityIdentifier("signIn.mfa.back")

            VStack(alignment: .leading, spacing: Spacing.xs) {
                Text("Two-step sign-in").font(AppTypography.largeTitle).foregroundStyle(AppColors.textPrimary)
                    .accessibilityAddTraits(.isHeader)
                Text(useRecoveryCode
                     ? "Enter one of the recovery codes you saved when you turned on two-step sign-in."
                     : "Enter the 6-digit code from your authenticator app.")
                    .foregroundStyle(AppColors.textSecondary).fixedSize(horizontal: false, vertical: true)
                Text("Signing in as \(username.trimmingCharacters(in: .whitespaces)).")
                    .font(.footnote).foregroundStyle(AppColors.textSecondary)
            }

            if useRecoveryCode {
                field("Recovery code", problem: codeProblem, hint: codeProblem == nil ? "Each recovery code works once." : nil) {
                    TextField("Recovery code", text: $recoveryCode, prompt: Text("abcd-efgh"))
                        .font(.body.monospaced()).focused($focus, equals: .recoveryCode)
                        .accessibilityIdentifier("signIn.mfa.recoveryCode")
                        .submitLabel(.go).onSubmit(verify)
                }
            } else {
                field("Authentication code", problem: codeProblem, hint: nil) {
                    TextField("Authentication code", text: $code, prompt: Text("123456"))
                        .textContentType(.oneTimeCode).keyboardType(.numberPad)
                        .font(.title2.monospacedDigit()).focused($focus, equals: .code)
                        .accessibilityIdentifier("signIn.mfa.code")
                }
            }

            errorText
            PrimaryButton(title: "Verify", isLoading: isWorking, action: verify)
                .accessibilityIdentifier("signIn.mfa.submit")
                .disabled(!canVerify)
                .opacity(canVerify ? 1 : 0.5)

            Button(useRecoveryCode ? "Use your authenticator app instead" : "Use a recovery code instead", action: toggleRecoveryCode)
                .font(.subheadline.weight(.medium))
                .frame(maxWidth: .infinity, minHeight: Size.tap).contentShape(Rectangle())
                .accessibilityIdentifier("signIn.mfa.toggle")
        }
        .onAppear { focus = useRecoveryCode ? .recoveryCode : .code }
    }

    @ViewBuilder private var errorText: some View {
        if let error {
            Text(error).font(.subheadline).foregroundStyle(AppColors.danger).fixedSize(horizontal: false, vertical: true)
        }
    }

    /// A visible label above the field (the placeholder is only an example), with its problem or hint below.
    private func field<Content: View>(_ title: String, problem: String?, hint: String?, @ViewBuilder _ content: () -> Content) -> some View {
        VStack(alignment: .leading, spacing: Spacing.xxs) {
            Text(title).font(.subheadline.weight(.medium)).foregroundStyle(AppColors.textPrimary).accessibilityHidden(true)
            content()
                .textInputAutocapitalization(.never).autocorrectionDisabled()
                .padding(.horizontal, Spacing.m).frame(minHeight: 52)
                .background(AppColors.surface, in: RoundedRectangle(cornerRadius: Radius.field))
                .overlay(RoundedRectangle(cornerRadius: Radius.field).stroke(problem == nil ? Color.clear : AppColors.danger, lineWidth: 1))
                .accessibilityHint(problem ?? hint ?? "")
            if let problem {
                Label(problem, systemImage: "exclamationmark.circle").font(.footnote).foregroundStyle(AppColors.danger)
                    .fixedSize(horizontal: false, vertical: true)
            } else if let hint {
                Text(hint).font(.footnote).foregroundStyle(AppColors.textSecondary).fixedSize(horizontal: false, vertical: true)
            }
        }
    }

    private func checkServer() {
        let text = server.trimmingCharacters(in: .whitespacesAndNewlines)
        serverProblem = text.isEmpty || Session.normalise(server: text) != nil ? nil
            : "That doesn't look like an address. Enter it like recipes.example.com or 192.168.1.20:5000."
    }

    private func signIn() {
        guard !isWorking, !server.isEmpty, !username.isEmpty, !password.isEmpty else { return }
        checkServer()
        guard serverProblem == nil else { focus = .server; return }
        isWorking = true; error = nil; credentialsProblem = nil
        Task {
            defer { isWorking = false }
            do { try await session.signIn(server: server, username: username.trimmingCharacters(in: .whitespaces), password: password) }
            catch let e as APIError where e.code == "mfa_required" {
                showCodeStep()
            } catch let APIError.server(_, code, message) where code == "invalid_credentials" {
                credentialsProblem = "\(message) Check both and try again."
                focus = .password
            } catch APIError.invalidServer {
                serverProblem = "That doesn't look like an address. Enter it like recipes.example.com."
                focus = .server
            } catch let APIError.server(status, _, _) where status == 404 || status == 405 {
                serverProblem = "Something answered at that address, but it isn't a Spoonmate server. Check the address, including any port."
                focus = .server
            } catch APIError.decoding {
                serverProblem = "Something answered at that address, but it isn't a Spoonmate server, or it needs updating."
                focus = .server
            } catch let e as APIError where e.isOffline {
                error = "You're offline. Connect to the internet (or your home network) and try again."
            } catch APIError.network {
                serverProblem = "Couldn't reach that server. Check the address, and that the server is running and reachable from this phone."
                focus = .server
            } catch { self.error = error.localizedDescription }
        }
    }

    // MARK: Two-step actions

    private var canVerify: Bool {
        useRecoveryCode ? !recoveryCode.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty : code.count == 6
    }

    private func showCodeStep() {
        code = ""; recoveryCode = ""; useRecoveryCode = false
        codeProblem = nil; error = nil
        step = .code
        focus = .code
    }

    private func backToPassword() {
        step = .password
        code = ""; recoveryCode = ""; useRecoveryCode = false
        codeProblem = nil; error = nil
        focus = .password
    }

    private func toggleRecoveryCode() {
        useRecoveryCode.toggle()
        codeProblem = nil; error = nil
        focus = useRecoveryCode ? .recoveryCode : .code
    }

    /// Keeps only digits (an autofilled or pasted code may carry spaces), and sends the code once it has all six.
    private func codeChanged(_ new: String) {
        let digits = String(new.filter { $0.isASCII && $0.isNumber }.prefix(6))
        guard digits == new else { code = digits; return }
        if !digits.isEmpty { codeProblem = nil }
        if digits.count == 6 { verify() }
    }

    private func verify() {
        guard !isWorking, canVerify else { return }
        isWorking = true; error = nil; codeProblem = nil
        let usingRecovery = useRecoveryCode
        Task {
            defer { isWorking = false }
            do {
                try await session.signIn(server: server, username: username.trimmingCharacters(in: .whitespaces), password: password,
                                         otp: usingRecovery ? nil : code,
                                         recoveryCode: usingRecovery ? recoveryCode : nil)
            } catch let e as APIError where e.code == "invalid_mfa_code" || e.code == "mfa_required" {
                if usingRecovery {
                    codeProblem = "That recovery code didn't work. It may have been used already."
                    focus = .recoveryCode
                } else {
                    codeProblem = "That code didn't work. Codes change every 30 seconds, so enter the one showing now."
                    code = ""
                    focus = .code
                }
            } catch let e as APIError where e.code == "rate_limited" {
                error = "Too many tries. Wait a few minutes, then try again."
            } catch let APIError.server(_, code, message) where code == "invalid_credentials" {
                // The password stopped working between the two steps (changed elsewhere, for example).
                backToPassword()
                credentialsProblem = "\(message) Check both and try again."
            } catch let e as APIError where e.isOffline {
                error = "You're offline. Connect to the internet (or your home network) and try again."
            } catch { self.error = error.localizedDescription }
        }
    }
}
