import CoreImage.CIFilterBuiltins
import SwiftUI
import UniformTypeIdentifiers

@MainActor @Observable
final class ProfileModel {
    var recipes = 0
    var favorites = 0
    var collections = 0

    func load(_ session: Session) async {
        async let all: Page<RecipeSummary>? = try? session.run { try await $0.get("/recipes", query: ["per_page": "1"]) }
        async let favs: Page<RecipeSummary>? = try? session.run { try await $0.get("/recipes", query: ["per_page": "1", "favorites": "1"]) }
        async let colls: ItemList<CollectionSummary>? = try? session.run { try await $0.get("/collections") }
        let (a, f, c) = await (all, favs, colls)
        recipes = a?.total ?? recipes; favorites = f?.total ?? favorites; collections = c?.items.count ?? collections
    }
}

/// Profile and settings, opened from the avatar on Recipes as a sheet with its own stack. Kitchen preferences
/// come first; account plumbing (email, password, devices, signing out) sits apart below them.
struct ProfileView: View {
    @Environment(Session.self) private var session
    @Environment(\.dismiss) private var dismiss
    @State private var model = ProfileModel()
    @State private var path: [AppRoute] = []
    @State private var showingAccount = false
    @State private var confirmSignOut = false

    var body: some View {
        NavigationStack(path: $path) {
            List {
                Section {
                    header
                    stats
                }
                .listRowBackground(Color.clear).listRowSeparator(.hidden)
                .listRowInsets(EdgeInsets(top: Spacing.xs, leading: 0, bottom: Spacing.xs, trailing: 0))
                if session.user?.mustChangePassword == true { changePasswordPrompt }
                Section("Kitchen") {
                    NavigationLink(value: AppRoute.cookLog) { Label("Cook history", systemImage: "fork.knife") }
                    NavigationLink(value: AppRoute.household) { Label("Household", systemImage: "person.2") }
                    NavigationLink(value: AppRoute.settings) { Label("Settings", systemImage: "gearshape") }
                }
                Section {
                    Button { showingAccount = true } label: { Label("Account", systemImage: "person.crop.circle") }
                        .foregroundStyle(AppColors.textPrimary)
                    NavigationLink(value: AppRoute.devices) { Label("Signed-in devices", systemImage: "iphone") }
                    if let on = session.user?.mfaEnabled {   // nil: the server predates two-step sign-in
                        NavigationLink { MFASettingsView() } label: {
                            LabeledContent {
                                Text(on ? "On" : "Off")
                            } label: {
                                Label("Two-step sign-in", systemImage: "lock.shield")
                            }
                        }
                        .accessibilityIdentifier("profile.mfa")
                    }
                } header: { Text("Account") }
                Section {
                    Button("Sign out", role: .destructive) { confirmSignOut = true }.foregroundStyle(AppColors.danger)
                }
            }
            .listStyle(.insetGrouped)
            .appBackground()
            .navigationTitle("Profile").navigationBarTitleDisplayMode(.inline)
            .toolbar { ToolbarItem(placement: .confirmationAction) { Button("Done") { dismiss() } } }
            .appDestinations()
            .task(id: session.dataVersion) { await model.load(session) }
            .sheet(isPresented: $showingAccount) { AccountSheet() }
            .confirmationDialog("Sign out of this device?", isPresented: $confirmSignOut, titleVisibility: .visible) {
                Button("Sign out", role: .destructive) { Task { await session.signOut() } }
            }
        }
        .safeAreaInset(edge: .bottom, spacing: 0) { StatusStack() }
    }

    /// An admin set this account's password (a new account, or a reset): ask the user to choose their own.
    private var changePasswordPrompt: some View {
        Section {
            VStack(alignment: .leading, spacing: Spacing.xs) {
                Label("Choose your own password", systemImage: "key.fill")
                    .font(.headline).foregroundStyle(AppColors.textPrimary)
                Text("An admin set your current password. Change it to one only you know.")
                    .font(.subheadline).foregroundStyle(AppColors.textSecondary)
                    .fixedSize(horizontal: false, vertical: true)
            }
            .padding(.vertical, Spacing.xs)
            Button { showingAccount = true } label: { Text("Change password").fontWeight(.semibold) }
                .accessibilityIdentifier("profile.mustChangePassword")
        }
    }

    private var header: some View {
        VStack(spacing: Spacing.xs) {
            AvatarView(name: session.user?.username ?? "", size: 84)
            Text(session.user?.username ?? "").font(AppTypography.title).foregroundStyle(AppColors.textPrimary)
            if let email = session.user?.email, !email.isEmpty { Text(email).font(.subheadline).foregroundStyle(AppColors.textSecondary) }
            if session.user?.isAdmin == true { Text("Admin").font(.caption.weight(.semibold)).foregroundStyle(AppColors.primary) }
        }
        .frame(maxWidth: .infinity)
        .accessibilityElement(children: .combine)
    }

    private var stats: some View {
        HStack(spacing: 0) {
            stat(model.recipes, "Recipes")
            Rectangle().fill(AppColors.separator).frame(width: 1, height: 32)
            stat(model.favorites, "Favorites")
            Rectangle().fill(AppColors.separator).frame(width: 1, height: 32)
            stat(model.collections, "Collections")
        }
        .padding(.vertical, Spacing.m)
        .background(AppColors.card, in: RoundedRectangle(cornerRadius: Radius.card))
        .overlay(RoundedRectangle(cornerRadius: Radius.card).stroke(AppColors.separator, lineWidth: 1))
    }

    private func stat(_ value: Int, _ label: String) -> some View {
        VStack(spacing: 2) {
            Text("\(value)").font(AppTypography.title2).foregroundStyle(AppColors.textPrimary).contentTransition(.numericText())
            Text(label).font(.caption).foregroundStyle(AppColors.textSecondary)
        }
        .frame(maxWidth: .infinity).accessibilityElement(children: .combine)
    }
}

// MARK: Account

struct AccountSheet: View {
    @Environment(Session.self) private var session
    @Environment(\.dismiss) private var dismiss
    @State private var email = ""
    @State private var current = ""
    @State private var new = ""
    @State private var message: String?
    @State private var error: String?
    @State private var confirmingDelete = false
    @State private var deletePassword = ""

    var body: some View {
        NavigationStack {
            Form {
                Section("Email") {
                    TextField("Email", text: $email).keyboardType(.emailAddress).textInputAutocapitalization(.never).autocorrectionDisabled()
                    Button("Save email") { Task { await saveEmail() } }
                }
                Section {
                    if session.user?.mustChangePassword == true {
                        Text("An admin set your current password. Enter it, then choose a new one.")
                            .font(.subheadline).foregroundStyle(AppColors.danger)
                    }
                    SecureField("Current password", text: $current)
                    SecureField("New password", text: $new)
                    Button("Change password") { Task { await changePassword() } }.disabled(current.isEmpty || new.isEmpty)
                } header: { Text("Password") } footer: { Text("At least 8 characters with letters and numbers. Other devices are signed out.") }
                if let message { Section { Text(message).foregroundStyle(AppColors.primary) } }
                Section {
                    Button("Delete account…", role: .destructive) { confirmingDelete = true }
                } footer: {
                    Text("Removes your account from the server, along with the recipes you added, your ratings, comments, collections, meal plan and shopping list. This can't be undone.")
                }
            }
            .appBackground()
            .navigationTitle("Account").navigationBarTitleDisplayMode(.inline)
            .toolbar { ToolbarItem(placement: .confirmationAction) { Button("Done") { dismiss() } } }
            .onAppear { email = session.user?.email ?? "" }
            .alert("Delete your account?", isPresented: $confirmingDelete) {
                SecureField("Your password", text: $deletePassword)
                Button("Delete", role: .destructive) { Task { await deleteAccount() } }
                Button("Cancel", role: .cancel) { deletePassword = "" }
            } message: {
                Text("Enter your password to permanently delete your account and everything you added.")
            }
            .errorAlert($error)
        }
    }

    private func saveEmail() async {
        struct Body: Encodable, Sendable { let email: String }
        let value = email
        do {
            let _: User = try await session.run { try await $0.send("PATCH", "/me", body: Body(email: value)) }
            await session.refreshUser(); message = "Email saved."
        } catch { self.error = error.localizedDescription }
    }

    private func deleteAccount() async {
        struct Body: Encodable, Sendable { let password: String }
        let body = Body(password: deletePassword)
        deletePassword = ""
        do {
            try await session.run { try await $0.send("DELETE", "/me", body: body) }
            session.accountDeleted()
        } catch let APIError.server(status, _, _) where status == 404 || status == 405 {
            self.error = "This server is too old to delete accounts from the app. Update the server, or ask its admin to remove your account."
        } catch { self.error = error.localizedDescription }
    }

    private func changePassword() async {
        struct Body: Encodable, Sendable { let currentPassword: String; let newPassword: String }
        let body = Body(currentPassword: current, newPassword: new)
        do {
            try await session.run { try await $0.send("POST", "/me/password", body: body) }
            current = ""; new = ""; message = "Password changed."
            session.passwordChanged()
        } catch { self.error = error.localizedDescription }
    }
}

struct DevicesView: View {
    @Environment(Session.self) private var session
    @State private var devices: [DeviceToken] = []
    @State private var error: String?

    var body: some View {
        List {
            Section {
                ForEach(devices) { d in
                    VStack(alignment: .leading, spacing: 2) {
                        HStack {
                            Text(d.name.isEmpty ? "Unnamed device" : d.name).foregroundStyle(AppColors.textPrimary)
                            if d.current { Text("This device").font(.caption.weight(.semibold)).foregroundStyle(AppColors.primary) }
                        }
                        Text("Signed in \(d.createdAt?.formatted(date: .abbreviated, time: .omitted) ?? "")" + (d.lastUsedAt.map { " · last used \($0.formatted(date: .abbreviated, time: .omitted))" } ?? ""))
                            .font(.caption).foregroundStyle(AppColors.textSecondary)
                    }
                    .listRowBackground(AppColors.card)
                    .swipeActions { if !d.current { Button("Sign out", role: .destructive) { Task { await revoke(d) } } } }
                }
            } footer: { Text("Swipe a device to sign it out.") }
        }
        .appBackground()
        .navigationTitle("Devices")
        .task { await load() }
        .errorAlert($error)
    }

    private func load() async {
        do { let result: ItemList<DeviceToken> = try await session.run { try await $0.get("/auth/tokens") }; devices = result.items }
        catch { self.error = error.localizedDescription }
    }

    private func revoke(_ d: DeviceToken) async {
        do { try await session.run { try await $0.send("DELETE", "/auth/tokens/\(d.id)") }; devices.removeAll { $0.id == d.id } }
        catch { self.error = error.localizedDescription }
    }
}

// MARK: Two-step sign-in

/// Turns two-step sign-in (an authenticator app code after the password) on and off, and replaces recovery codes.
/// Pushed from Profile, and from admin screens when the site requires it of admins.
struct MFASettingsView: View {
    @Environment(Session.self) private var session
    @Environment(\.openURL) private var openURL
    @State private var status: MFAStatus?
    @State private var setup: MFASetup?
    @State private var code = ""
    /// Shown under the code field (a wrong code, too many tries).
    @State private var codeProblem: String?
    /// Shown above the next step (the setup expired, no app opened the link).
    @State private var setupProblem: String?
    /// Just made: shown once, until the user says they've saved them.
    @State private var recoveryCodes: [String]?
    @State private var confirming: MFAConfirmSheet.Action?
    @State private var isWorking = false
    @State private var error: String?
    @FocusState private var codeFocused: Bool

    var body: some View {
        Form {
            if let recoveryCodes {
                RecoveryCodesSections(codes: recoveryCodes) { self.recoveryCodes = nil }
            } else if let setup {
                setupSections(setup)
            } else if let status {
                if status.enabled { onSections(status) } else { offSections }
            } else if error == nil {
                Section { ProgressView().frame(maxWidth: .infinity) }.listRowBackground(Color.clear)
            }
        }
        .appBackground()
        .navigationTitle("Two-step sign-in").navigationBarTitleDisplayMode(.inline)
        .navigationBarBackButtonHidden(recoveryCodes != nil)
        .interactiveDismissDisabled(recoveryCodes != nil || setup != nil)
        .task { await load() }
        .sheet(item: $confirming) { action in
            MFAConfirmSheet(action: action) { codes in
                if let codes { recoveryCodes = codes } else { session.setMFAEnabled(false) }
                await load()
                await session.refreshUser()
            }
        }
        .errorAlert($error)
    }

    // MARK: Off

    @ViewBuilder private var offSections: some View {
        Section {
            Text("After your password, the app and website also ask for a 6-digit code from an authenticator app on your phone. Someone who learns your password still can't get in.")
                .foregroundStyle(AppColors.textPrimary)
        } header: { Text("Off") }
        if let setupProblem { Section { Text(setupProblem).foregroundStyle(AppColors.danger) } }
        Section {
            Button { Task { await startSetup() } } label: {
                HStack { Text("Set up").fontWeight(.semibold); Spacer(); if isWorking { ProgressView() } }
            }
            .disabled(isWorking)
            .accessibilityIdentifier("mfa.setUp")
        } footer: { Text("You'll need an authenticator app, such as Passwords on this iPhone.") }
    }

    // MARK: Setting up

    @ViewBuilder private func setupSections(_ setup: MFASetup) -> some View {
        Section {
            Button { addToAuthenticator(setup) } label: {
                Label("Add to authenticator app", systemImage: "key.viewfinder")
                    .font(.body.weight(.semibold)).frame(maxWidth: .infinity, minHeight: Size.tap)
            }
            .buttonStyle(.borderedProminent).tint(AppColors.primary)
            .listRowInsets(EdgeInsets()).listRowBackground(Color.clear)
            .accessibilityIdentifier("mfa.addToApp")
        } header: { Text("Step 1: add it") } footer: {
            Text("Opens Passwords, or the authenticator app you use, on this iPhone. Then come back here.")
        }
        if let setupProblem { Section { Text(setupProblem).foregroundStyle(AppColors.danger) } }
        Section {
            if let qr = QRCode.image(for: setup.otpauthUri) {
                Image(uiImage: qr).interpolation(.none).resizable().scaledToFit()
                    .frame(maxWidth: 200).padding(Spacing.s)
                    .background(Color.white, in: RoundedRectangle(cornerRadius: Radius.card))
                    .frame(maxWidth: .infinity)
                    .accessibilityLabel("QR code for adding two-step sign-in to an authenticator app on another device")
            }
            HStack {
                Text(setup.groupedSecret).font(.body.monospaced()).textSelection(.enabled)
                    .foregroundStyle(AppColors.textPrimary)
                    .accessibilityLabel("Setup key \(setup.secret.map(String.init).joined(separator: " "))")
                Spacer()
                Button { Clipboard.copySecret(setup.secret) } label: {
                    Image(systemName: "doc.on.doc").frame(minWidth: Size.tap, minHeight: Size.tap)
                }
                .buttonStyle(.borderless)
                .accessibilityLabel("Copy setup key")
            }
        } header: { Text("Or on another device") } footer: {
            Text("Scan the code with an authenticator app on another phone or tablet, or type the setup key into it.")
        }
        Section {
            TextField("6-digit code", text: $code, prompt: Text("123456"))
                .textContentType(.oneTimeCode).keyboardType(.numberPad)
                .font(.title2.monospacedDigit()).focused($codeFocused)
                .onChange(of: code) { _, new in
                    let digits = String(MFACode.digits(new).prefix(6))
                    if digits != new { code = digits }
                    if !digits.isEmpty { codeProblem = nil }
                }
                .accessibilityIdentifier("mfa.code")
            if let codeProblem { Text(codeProblem).font(.footnote).foregroundStyle(AppColors.danger) }
            Button { Task { await turnOn() } } label: {
                HStack { Text("Turn on").fontWeight(.semibold); Spacer(); if isWorking { ProgressView() } }
            }
            .disabled(code.count != 6 || isWorking)
            .accessibilityIdentifier("mfa.turnOn")
        } header: { Text("Step 2: enter the code") } footer: {
            Text("Enter the 6-digit code the app now shows for Spoonmate. Your other devices are signed out; this one stays signed in.")
        }
        Section {
            Button("Cancel setup", role: .cancel) { self.setup = nil; code = ""; codeProblem = nil; setupProblem = nil }
        }
    }

    // MARK: On

    @ViewBuilder private func onSections(_ status: MFAStatus) -> some View {
        Section {
            LabeledContent("Status", value: "On")
            if let since = status.enabledAt {
                LabeledContent("Since", value: since.formatted(date: .abbreviated, time: .omitted))
            }
            LabeledContent("Recovery codes left", value: "\(status.recoveryCodesLeft)")
        } footer: {
            Text(status.recoveryCodesLeft <= 3
                 ? "You're running low on recovery codes. Make new ones and save them somewhere safe."
                 : "Signing in asks for a code from your authenticator app. A recovery code works once if you lose your phone.")
        }
        Section {
            Button("New recovery codes") { confirming = .newCodes }
                .accessibilityIdentifier("mfa.newCodes")
            Button("Turn off", role: .destructive) { confirming = .turnOff }
                .foregroundStyle(AppColors.danger)
                .accessibilityIdentifier("mfa.turnOff")
        } footer: { Text("New codes replace the old ones. Turning it off signs out your other devices.") }
    }

    // MARK: Actions

    private func load() async {
        do { status = try await session.run { try await $0.get("/me/mfa") } }
        catch let APIError.server(http, _, _) where http == 404 {
            self.error = "This server doesn't support two-step sign-in yet. Ask its admin to update it."
        } catch {
            if status == nil { self.error = error.localizedDescription }   // a failed refresh keeps what's shown
        }
    }

    private func startSetup() async {
        isWorking = true
        defer { isWorking = false }
        setupProblem = nil
        do {
            setup = try await session.run { try await $0.send("POST", "/me/mfa/setup") }
            code = ""; codeProblem = nil
        } catch let e as APIError where e.code == "conflict" {
            await load()   // already on (turned on from the website): show that instead
            session.setMFAEnabled(true)
        } catch { self.error = error.localizedDescription }
    }

    private func addToAuthenticator(_ setup: MFASetup) {
        guard let url = setup.url else { return }
        setupProblem = nil
        openURL(url) { accepted in
            if accepted { codeFocused = true }
            else { setupProblem = "No app on this iPhone opened the setup link. Copy the setup key into your authenticator app instead." }
        }
    }

    private func turnOn() async {
        isWorking = true
        defer { isWorking = false }
        let body = MFAEnableRequest(code: code)
        do {
            let result: MFARecoveryCodes = try await session.run { try await $0.send("POST", "/me/mfa/enable", body: body) }
            session.setMFAEnabled(true)
            setup = nil; code = ""; codeProblem = nil
            recoveryCodes = result.recoveryCodes
            await load()
            await session.refreshUser()
        } catch let APIError.server(http, kind, message) where kind == "invalid_mfa_code" || http == 429 {
            codeProblem = message
            code = ""
            codeFocused = true
        } catch let APIError.server(http, _, _) where http == 422 {
            setup = nil; code = ""
            setupProblem = "That setup expired after 15 minutes. Tap Set up to start again, and remove the old Spoonmate entry from your authenticator app."
        } catch let e as APIError where e.code == "conflict" {
            setup = nil
            await load()
        } catch { self.error = error.localizedDescription }
    }
}

/// The recovery codes, shown once right after they're made, with an explicit "I've saved these" to move on.
private struct RecoveryCodesSections: View {
    let codes: [String]
    let onSaved: () -> Void

    private var text: String { codes.joined(separator: "\n") }

    var body: some View {
        Section {
            ForEach(codes, id: \.self) { code in
                Text(code).font(.body.monospaced()).textSelection(.enabled).foregroundStyle(AppColors.textPrimary)
            }
        } header: { Text("Your recovery codes") } footer: {
            Text("If you lose your phone, each code signs you in once in place of an authenticator code. Save them in a password manager or somewhere safe. They won't be shown again.")
        }
        Section {
            Button("Copy all", systemImage: "doc.on.doc") { Clipboard.copySecret(text) }
                .accessibilityLabel("Copy all recovery codes")
            ShareLink(item: text, subject: Text("Spoonmate recovery codes")) {
                Label("Share", systemImage: "square.and.arrow.up")
            }
            .accessibilityLabel("Share recovery codes")
        }
        Section {
            Button(action: onSaved) { Text("I've saved these").fontWeight(.semibold) }
                .accessibilityIdentifier("mfa.savedCodes")
        }
    }
}

/// Password and a code, to make new recovery codes or turn two-step sign-in off. Errors show under the field they're about.
private struct MFAConfirmSheet: View {
    enum Action: String, Identifiable { case newCodes, turnOff; var id: String { rawValue } }

    @Environment(Session.self) private var session
    @Environment(\.dismiss) private var dismiss
    let action: Action
    /// New recovery codes, or nil after turning it off.
    let onDone: ([String]?) async -> Void
    @State private var password = ""
    @State private var code = ""
    @State private var passwordProblem: String?
    @State private var codeProblem: String?
    @State private var problem: String?
    @State private var isWorking = false
    private enum Field { case password, code }
    @FocusState private var focus: Field?

    private var allowsRecoveryCode: Bool { action == .turnOff }
    private var canSubmit: Bool {
        !password.isEmpty && (allowsRecoveryCode ? !code.trimmingCharacters(in: .whitespaces).isEmpty : MFACode.digits(code).count == 6)
    }

    var body: some View {
        NavigationStack {
            Form {
                Section {
                    SecureField("Password", text: $password).textContentType(.password).focused($focus, equals: .password)
                        .submitLabel(.next).onSubmit { focus = .code }
                        .onChange(of: password) { _, new in if !new.isEmpty { passwordProblem = nil } }
                    if let passwordProblem { Text(passwordProblem).font(.footnote).foregroundStyle(AppColors.danger) }
                } header: { Text("Your password") }
                Section {
                    Group {
                        if allowsRecoveryCode {
                            TextField("Code", text: $code, prompt: Text("123456 or a recovery code"))
                                .textContentType(.oneTimeCode).textInputAutocapitalization(.never).autocorrectionDisabled()
                                .font(.body.monospaced())
                        } else {
                            TextField("6-digit code", text: $code, prompt: Text("123456"))
                                .textContentType(.oneTimeCode).keyboardType(.numberPad).font(.body.monospacedDigit())
                        }
                    }
                    .focused($focus, equals: .code)
                    .onChange(of: code) { _, new in if !new.isEmpty { codeProblem = nil } }
                    if let codeProblem { Text(codeProblem).font(.footnote).foregroundStyle(AppColors.danger) }
                } header: { Text("Code") } footer: {
                    Text(allowsRecoveryCode ? "The 6-digit code from your authenticator app, or one of your recovery codes."
                                            : "The 6-digit code from your authenticator app.")
                }
                if let problem { Section { Text(problem).foregroundStyle(AppColors.danger) } }
                Section {
                    Button(role: action == .turnOff ? .destructive : nil) { Task { await submit() } } label: {
                        HStack {
                            Text(action == .turnOff ? "Turn off two-step sign-in" : "Make new recovery codes").fontWeight(.semibold)
                            Spacer()
                            if isWorking { ProgressView() }
                        }
                    }
                    .disabled(!canSubmit || isWorking)
                    .accessibilityIdentifier("mfa.confirm")
                } footer: {
                    Text(action == .turnOff ? "Your other devices are signed out. You can turn it on again any time."
                                            : "Your old recovery codes stop working.")
                }
            }
            .appBackground()
            .navigationTitle(action == .turnOff ? "Turn Off" : "New Recovery Codes").navigationBarTitleDisplayMode(.inline)
            .toolbar { ToolbarItem(placement: .cancellationAction) { Button("Cancel") { dismiss() } } }
            .onAppear { focus = .password }
        }
        .presentationDetents([.medium, .large])
    }

    private func submit() async {
        isWorking = true
        defer { isWorking = false }
        problem = nil; passwordProblem = nil; codeProblem = nil
        let body = MFAConfirmRequest(password: password, code: code)
        do {
            if action == .turnOff {
                try await session.run { try await $0.send("DELETE", "/me/mfa", body: body) }
                dismiss()
                await onDone(nil)
            } else {
                let result: MFARecoveryCodes = try await session.run { try await $0.send("POST", "/me/mfa/recovery-codes", body: body) }
                dismiss()
                await onDone(result.recoveryCodes)
            }
        } catch let APIError.server(_, kind, message) where kind == "invalid_credentials" {
            passwordProblem = message; password = ""; focus = .password
        } catch let APIError.server(_, kind, message) where kind == "invalid_mfa_code" {
            codeProblem = message; code = ""; focus = .code
        } catch {
            problem = error.localizedDescription   // rate_limited, conflict, offline: said here, not in an alert over the sheet
        }
    }
}

/// QR codes drawn on the phone, so the setup secret never goes to a QR service.
enum QRCode {
    /// A crisp black-on-white image of `text`, or nil if CoreImage can't encode it.
    static func image(for text: String, scale: CGFloat = 10) -> UIImage? {
        let filter = CIFilter.qrCodeGenerator()
        filter.message = Data(text.utf8)
        filter.correctionLevel = "M"
        guard let output = filter.outputImage?.transformed(by: CGAffineTransform(scaleX: scale, y: scale)),
              let cgImage = CIContext().createCGImage(output, from: output.extent) else { return nil }
        return UIImage(cgImage: cgImage)
    }
}

private enum Clipboard {
    /// Copies a secret to this phone only (not to the user's other devices through Universal Clipboard).
    static func copySecret(_ text: String) {
        UIPasteboard.general.setItems([[UTType.plainText.identifier: text]], options: [.localOnly: true])
    }
}
