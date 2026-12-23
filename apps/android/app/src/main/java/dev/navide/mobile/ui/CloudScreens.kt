package dev.navide.mobile.ui

import android.content.ActivityNotFoundException
import android.content.Intent
import android.net.Uri
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.text.KeyboardActions
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.filled.ArrowBack
import androidx.compose.material.icons.automirrored.filled.KeyboardArrowRight
import androidx.compose.material.icons.filled.Close
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Button
import androidx.compose.material3.ButtonDefaults
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.ImeAction
import androidx.compose.ui.text.input.KeyboardCapitalization
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.text.input.PasswordVisualTransformation
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import dev.navide.mobile.R
import dev.navide.mobile.cloud.CloudCredential
import dev.navide.mobile.cloud.CloudError
import dev.navide.mobile.cloud.PASSWORD_RESET_URL
import dev.navide.mobile.cloud.cloudErrorMessage

/** Settings → This phone → Navide Cloud: sign in when signed out, the account when signed in. */
enum class CloudPage { SignIn, Account, Delete }

private const val NAVIDE_CLOUD = "Navide Cloud"

/** Not paired: what the pairing screen shows below the scan button. */
enum class PairingCloudEntry { SignInButton, AccountRow }

fun pairingCloudEntry(credential: CloudCredential?): PairingCloudEntry =
    if (credential == null) PairingCloudEntry.SignInButton else PairingCloudEntry.AccountRow

/**
 * Not paired, once the sign-in changes: signed in, the sign-in page closes;
 * signed out or deleted, the account's pages close. Either way the pairing screen shows.
 */
fun pairingCloudPageAfter(page: CloudPage?, signedIn: Boolean): CloudPage? = when {
    signedIn && page == CloudPage.SignIn -> null
    !signedIn && page != CloudPage.SignIn -> null
    else -> page
}

/**
 * Settings → This phone: the Navide Cloud row, with the account's email or "Not signed in".
 * Without [divider] when it sits alone in a card (the pairing screen).
 */
@Composable
fun CloudRow(credential: CloudCredential?, divider: Boolean = true, onClick: () -> Unit) {
    val c = colors
    Row(
        Modifier.fillMaxWidth().clickable(role = Role.Button, onClick = onClick).heightIn(min = 56.dp).padding(14.dp),
        verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.spacedBy(12.dp),
    ) {
        Text(NAVIDE_CLOUD, fontSize = 16.sp, fontWeight = FontWeight.SemiBold, color = c.text)
        Spacer(Modifier.weight(1f))
        Text(
            credential?.email ?: stringResource(R.string.cloud_signedOut),
            fontSize = 15.sp,
            color = c.muted,
            maxLines = 1,
            overflow = TextOverflow.Ellipsis,
        )
        Icon(Icons.AutoMirrored.Filled.KeyboardArrowRight, contentDescription = null, tint = c.muted)
    }
    if (divider) HorizontalDivider(color = c.border)
}

/** A page's bar: back (or close, for signing in), then the title. */
@Composable
private fun CloudBar(title: String, close: Boolean = false, onBack: () -> Unit) {
    val c = colors
    Column {
        Row(Modifier.fillMaxWidth().background(c.card).padding(end = 16.dp, top = 4.dp, bottom = 4.dp), verticalAlignment = Alignment.CenterVertically) {
            IconButton(onClick = onBack) {
                if (close) {
                    Icon(Icons.Filled.Close, contentDescription = stringResource(R.string.pairing_cancel), tint = c.accent)
                } else {
                    Icon(Icons.AutoMirrored.Filled.ArrowBack, contentDescription = stringResource(R.string.common_back), tint = c.accent)
                }
            }
            Text(title, fontSize = 20.sp, fontWeight = FontWeight.Bold, color = c.text, modifier = Modifier.padding(start = 4.dp))
        }
        HorizontalDivider(color = c.border)
    }
}

@Composable
private fun PasswordField(value: String, onChange: (String) -> Unit, enabled: Boolean, onDone: () -> Unit) {
    OutlinedTextField(
        value = value,
        onValueChange = onChange,
        label = { Text(stringResource(R.string.cloud_password)) },
        singleLine = true,
        enabled = enabled,
        visualTransformation = PasswordVisualTransformation(),
        keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Password, autoCorrectEnabled = false, imeAction = ImeAction.Done),
        keyboardActions = KeyboardActions(onDone = { onDone() }),
        modifier = Modifier.fillMaxWidth(),
    )
}

@Composable
private fun BusyLabel(busy: Boolean, label: String) {
    if (busy) CircularProgressIndicator(Modifier.size(20.dp), strokeWidth = 2.dp, color = MaterialTheme.colorScheme.onPrimary) else Text(label, fontWeight = FontWeight.SemiBold)
}

/** Signing in to Navide Cloud, as its own page: email and password only. */
@Composable
fun CloudSignInPage(busy: Boolean, onSignIn: (String, String, (CloudError?) -> Unit) -> Unit, onClose: () -> Unit) {
    val c = colors
    var email by rememberSaveable { mutableStateOf("") }
    var password by rememberSaveable { mutableStateOf("") }
    var error by rememberSaveable { mutableStateOf<CloudError?>(null) }
    val canSignIn = !busy && email.isNotBlank() && password.isNotEmpty()
    val signIn = { if (canSignIn) onSignIn(email.trim(), password) { error = it } }
    Column(Modifier.fillMaxSize()) {
        CloudBar(stringResource(R.string.cloud_signIn_title), close = true, onBack = onClose)
        Column(Modifier.fillMaxWidth().verticalScroll(rememberScrollState()).padding(16.dp), verticalArrangement = Arrangement.spacedBy(12.dp)) {
            OutlinedTextField(
                value = email,
                onValueChange = { email = it },
                label = { Text(stringResource(R.string.cloud_email)) },
                singleLine = true,
                enabled = !busy,
                keyboardOptions = KeyboardOptions(
                    capitalization = KeyboardCapitalization.None,
                    autoCorrectEnabled = false,
                    keyboardType = KeyboardType.Email,
                    imeAction = ImeAction.Next,
                ),
                modifier = Modifier.fillMaxWidth(),
            )
            PasswordField(password, { password = it }, enabled = !busy, onDone = signIn)
            val e = error
            if (e != null) {
                Text(stringResource(cloudErrorMessage(e)), fontSize = 13.sp, color = MaterialTheme.colorScheme.error, modifier = Modifier.padding(horizontal = 4.dp))
            } else {
                Text(stringResource(R.string.cloud_signIn_footer), fontSize = 13.sp, color = c.muted, modifier = Modifier.padding(horizontal = 4.dp))
            }
            Button(onClick = signIn, enabled = canSignIn, modifier = Modifier.fillMaxWidth().heightIn(min = 48.dp)) {
                BusyLabel(busy, stringResource(R.string.cloud_signIn))
            }
            val context = LocalContext.current
            Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.Center) {
                TextButton(
                    onClick = {
                        val (action, url) = forgotPasswordLink()
                        try {
                            context.startActivity(Intent(action, Uri.parse(url)))
                        } catch (_: ActivityNotFoundException) {
                        }
                    },
                    modifier = Modifier.heightIn(min = 48.dp),
                ) {
                    Text(stringResource(R.string.cloud_forgotPassword), fontSize = 15.sp, color = c.accent)
                }
            }
        }
    }
}

/** What "Forgot password?" opens: the reset page, in the browser (an ACTION_VIEW intent). */
fun forgotPasswordLink(): Pair<String, String> = Intent.ACTION_VIEW to PASSWORD_RESET_URL

/** Settings → Navide Cloud, when signed in: the account, Sign Out (with a confirm) and Delete Account. */
@Composable
fun CloudAccountPage(credential: CloudCredential?, busy: Boolean, askFirst: Boolean, onSignOut: () -> Unit, onDelete: () -> Unit, onBack: () -> Unit) {
    val c = colors
    val danger = MaterialTheme.colorScheme.error
    var asking by rememberSaveable { mutableStateOf(askFirst) }
    Column(Modifier.fillMaxSize()) {
        CloudBar(NAVIDE_CLOUD, onBack = onBack)
        Column(Modifier.fillMaxWidth().verticalScroll(rememberScrollState()).padding(16.dp), verticalArrangement = Arrangement.spacedBy(12.dp)) {
            Column(Modifier.fillMaxWidth().card(c)) {
                listOf(R.string.cloud_account to credential?.email, R.string.cloud_name to credential?.displayName).forEachIndexed { i, (label, value) ->
                    if (i > 0) HorizontalDivider(color = c.border, modifier = Modifier.padding(start = 14.dp))
                    Row(Modifier.fillMaxWidth().heightIn(min = 56.dp).padding(14.dp), verticalAlignment = Alignment.CenterVertically) {
                        Text(stringResource(label), fontSize = 16.sp, color = c.text)
                        Spacer(Modifier.width(16.dp).weight(1f))
                        Text(value ?: "", fontSize = 15.sp, color = c.muted, maxLines = 1, overflow = TextOverflow.Ellipsis)
                    }
                }
            }
            Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
                Text(
                    stringResource(R.string.cloud_signOut),
                    fontSize = 16.sp,
                    fontWeight = FontWeight.SemiBold,
                    color = danger,
                    modifier = Modifier.fillMaxWidth().card(c).clickable(enabled = !busy, role = Role.Button) { asking = true }.heightIn(min = 56.dp).padding(14.dp),
                )
                Text(stringResource(R.string.cloud_signOut_footer), fontSize = 13.sp, color = c.muted, modifier = Modifier.padding(horizontal = 4.dp))
            }
            Row(
                Modifier.fillMaxWidth().card(c).clickable(role = Role.Button, onClick = onDelete).heightIn(min = 56.dp).padding(14.dp),
                verticalAlignment = Alignment.CenterVertically,
            ) {
                Text(stringResource(R.string.cloud_delete), fontSize = 16.sp, fontWeight = FontWeight.SemiBold, color = danger, modifier = Modifier.weight(1f))
                Icon(Icons.AutoMirrored.Filled.KeyboardArrowRight, contentDescription = null, tint = c.muted)
            }
        }
    }
    if (asking) {
        AlertDialog(
            onDismissRequest = { asking = false },
            containerColor = c.card,
            title = { Text(stringResource(R.string.cloud_signOut_confirmTitle), color = c.text, fontSize = 18.sp, fontWeight = FontWeight.SemiBold) },
            text = { Text(stringResource(R.string.cloud_signOut_confirmMessage), color = c.muted, fontSize = 15.sp) },
            confirmButton = {
                TextButton(onClick = {
                    asking = false
                    onSignOut()
                }) { Text(stringResource(R.string.cloud_signOut), color = danger, fontWeight = FontWeight.SemiBold) }
            },
            dismissButton = {
                TextButton(onClick = { asking = false }) { Text(stringResource(R.string.pairing_cancel), color = c.accent) }
            },
        )
    }
}

/** Settings → Navide Cloud → Delete Account: only with the password typed again. */
@Composable
fun CloudDeletePage(busy: Boolean, onDelete: (String, (CloudError?) -> Unit) -> Unit, onBack: () -> Unit) {
    val c = colors
    var password by rememberSaveable { mutableStateOf("") }
    var error by rememberSaveable { mutableStateOf<CloudError?>(null) }
    val canDelete = !busy && password.isNotEmpty()
    val delete = { if (canDelete) onDelete(password) { error = it } }
    Column(Modifier.fillMaxSize()) {
        CloudBar(stringResource(R.string.cloud_delete), onBack = onBack)
        Column(Modifier.fillMaxWidth().verticalScroll(rememberScrollState()).padding(16.dp), verticalArrangement = Arrangement.spacedBy(12.dp)) {
            Text(stringResource(R.string.cloud_delete_header), fontSize = 13.sp, fontWeight = FontWeight.SemiBold, color = c.muted, modifier = Modifier.padding(horizontal = 4.dp))
            PasswordField(password, { password = it }, enabled = !busy, onDone = delete)
            error?.let {
                Text(stringResource(cloudErrorMessage(it, deleting = true)), fontSize = 13.sp, color = MaterialTheme.colorScheme.error, modifier = Modifier.padding(horizontal = 4.dp))
            }
            Text(stringResource(R.string.cloud_delete_footer), fontSize = 13.sp, color = c.muted, modifier = Modifier.padding(horizontal = 4.dp))
            Button(
                onClick = delete,
                enabled = canDelete,
                colors = ButtonDefaults.buttonColors(containerColor = MaterialTheme.colorScheme.error, contentColor = MaterialTheme.colorScheme.onError),
                modifier = Modifier.fillMaxWidth().heightIn(min = 48.dp),
            ) {
                BusyLabel(busy, stringResource(R.string.cloud_delete_button))
            }
        }
    }
}

/** Settings → Agent widgets, signed out: what signing in brings, and the way to sign in. */
@Composable
fun AgentWidgetsSignedOut(onSignIn: () -> Unit) {
    val c = colors
    Column(Modifier.fillMaxWidth().card(c)) {
        Text(stringResource(R.string.agentWidgets_signedOut), fontSize = 16.sp, color = c.muted, modifier = Modifier.padding(14.dp))
        HorizontalDivider(color = c.border, modifier = Modifier.padding(start = 14.dp))
        Text(
            stringResource(R.string.cloud_signIn_title),
            fontSize = 16.sp,
            fontWeight = FontWeight.SemiBold,
            color = c.accent,
            modifier = Modifier.fillMaxWidth().clickable(role = Role.Button, onClick = onSignIn).heightIn(min = 48.dp).padding(14.dp),
        )
    }
}
