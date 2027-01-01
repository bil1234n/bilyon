import {useNavigation} from '@react-navigation/native';
import type {NativeStackNavigationProp} from '@react-navigation/native-stack';
import React, {useState} from 'react';
import {View} from 'react-native';
import {formatMinor} from '../../lib/money';
import type {MainStackParams} from '../../navigation/types';
import {useApp} from '../../state/AppContext';
import {useAsk} from '../../ui/Ask';
import {
  Avatar, Button, Card, Divider, ListItem, Pill, Row, Screen, Section, Segmented, Sheet, Text, TextField, Toggle,
} from '../../ui/components';
import {Icon, IconName} from '../../ui/Icon';
import type {ThemePreference} from '../../ui/theme';
import {useTheme} from '../../ui/theme';
import {useToast} from '../../ui/Toast';
import {errorText} from '../errors';

function Item({icon, title, subtitle, onPress, right}: {icon: IconName; title: string; subtitle?: string;
  onPress?(): void; right?: React.ReactNode}): React.JSX.Element {
  const t = useTheme();
  return (
    <ListItem title={title} subtitle={subtitle} onPress={onPress} chevron={!!onPress} right={right}
              left={<View style={{width: 36, height: 36, borderRadius: 11, backgroundColor: t.c.surfaceAlt,
                alignItems: 'center', justifyContent: 'center'}}><Icon name={icon} size={19} color={t.c.textMuted} /></View>} />
  );
}

export function ProfileScreen(): React.JSX.Element {
  const t = useTheme();
  const toast = useToast();
  const ask = useAsk();
  const nav = useNavigation<NativeStackNavigationProp<MainStackParams>>();
  const {api, me, session, refresh, hardware, liveStatus, themePreference, setThemePreference, signOut} = useApp();
  const [editing, setEditing] = useState(false);
  const [name, setName] = useState(me?.user.display_name ?? '');
  const [saving, setSaving] = useState(false);
  const total = (me?.accounts ?? []).filter(a => a.kind === 'USER_WALLET');

  return (
    <Screen title="Profile">
      <Card style={{alignItems: 'center', paddingVertical: 24}}>
        <Avatar name={me?.user.display_name ?? session?.user.handle ?? '?'} size={76} />
        <Text variant="headline" style={{marginTop: 12}}>{me?.user.display_name}</Text>
        <Text variant="callout" tone="muted">@{session?.user.handle}</Text>
        <Row gap={8} style={{marginTop: 12}}>
          <Pill label={me?.user.kyc_level ? 'Checked by ID' : 'Name not checked'} icon="shield"
                tone={me?.user.kyc_level ? 'success' : 'warning'} />
          {liveStatus === 'open' ? null : <Pill label="No connection" />}
          {hardware.mode === 'simulator' ? <Pill label="Demo phone" tone="info" /> : null}
        </Row>
        <Button title="Edit profile" kind="ghost" size="md" style={{marginTop: 16, alignSelf: 'stretch'}}
                onPress={() => {
                  setName(me?.user.display_name ?? '');
                  setEditing(true);
                }} />
      </Card>

      <Section title="Wallets">
        <Card padded={false} style={{paddingHorizontal: 16}}>
          {total.map((w, i) => (
            <View key={w.id}>
              {i ? <Divider inset={48} /> : null}
              <Item icon="wallet" title={w.currency} right={<Text variant="subhead">{formatMinor(w.balance, w.currency)}</Text>} />
            </View>
          ))}
        </Card>
      </Section>

      <Section title="Security">
        <Card padded={false} style={{paddingHorizontal: 16}}>
          <Item icon="lock" title="Security" subtitle="Fingerprint, PIN, freeze, phones, activity"
                onPress={() => nav.navigate('Security')} />
          <Divider inset={48} />
          <Item icon="offline" title="Offline payments" subtitle="Phones that can carry money" onPress={() => nav.navigate('Devices')} />
          <Divider inset={48} />
          <Item icon="face" title="Pay on another phone" subtitle="For when yours is off or at home" onPress={() => nav.navigate('GuestPay')} />
          <Divider inset={48} />
          <Item icon="shield" title="Spending limits" subtitle="Daily limit and usage" onPress={() => nav.navigate('Limits')} />
          <Divider inset={48} />
          <Item icon="idcard" title="Verification" subtitle={me?.user.kyc_level ? 'Your ID is checked' : 'Check your ID to raise your limits'}
                onPress={() => nav.navigate('Verification')} />
        </Card>
      </Section>

      <Section title="Money">
        <Card padded={false} style={{paddingHorizontal: 16}}>
          <Item icon="receipt" title="Statements" subtitle="Monthly PDF or CSV" onPress={() => nav.navigate('Statements')} />
          <Divider inset={48} />
          <Item icon="store" title="Payments to businesses" subtitle="Receipts and disputes"
                onPress={() => nav.navigate('BusinessPayments')} />
          <Divider inset={48} />
          <Item icon="refresh" title="Subscriptions" subtitle="Recurring payments you approved"
                onPress={() => nav.navigate('Subscriptions')} />
          <Divider inset={48} />
          <Item icon="bolt" title="Bills & airtime" onPress={() => nav.navigate('Bills')} />
          <Divider inset={48} />
          <Item icon="bell" title="SMS receipts" subtitle="Text me when money arrives or a bill is paid"
                right={<Toggle value={!!me?.user.sms_receipts} label="SMS receipts" onChange={async on => {
                                 await api.setSmsReceipts(on).catch(e => toast({tone: 'danger', title: errorText(e)}));
                                 await refresh();
                               }} />} />
        </Card>
      </Section>

      <Section title="Appearance">
        <Segmented<ThemePreference> value={themePreference} onChange={setThemePreference}
                                    options={[{value: 'system', label: 'System'}, {value: 'light', label: 'Light'},
                                      {value: 'dark', label: 'Dark'}]} />
      </Section>

      <Section title="More">
        <Card padded={false} style={{paddingHorizontal: 16}}>
          <Item icon="split" title="Split a bill" onPress={() => nav.navigate('Split')} />
          <Divider inset={48} />
          {hardware.mode === 'simulator' || __DEV__ ? <Item icon="grid" title="Mini-apps" subtitle="Shops that live inside Bilyon"
                onPress={() => nav.navigate('MiniApps')} /> : null}
          {hardware.mode === 'simulator' || __DEV__ ? <Divider inset={48} /> : null}
          <Item icon="flick" title="Flick to send" subtitle="Throw money to someone across the table" onPress={() => nav.navigate('Flick')} />
          {hardware.mode === 'simulator' ? <Divider inset={48} /> : null}
          {hardware.mode === 'simulator' ? <Item icon="cpu" title="Demo phone" subtitle="Make the pretend fingerprint fail, or change the server"
                onPress={() => nav.navigate('Simulator')} /> : null}
        </Card>
      </Section>

      <Button title="Sign out" kind="danger" icon="logout" style={{marginTop: 28}} onPress={() =>
        void ask({title: 'Sign out?', message: 'This phone stays trusted, so next time you only need your PIN.', yes: 'Sign out',
          danger: true}).then(yes => (yes ? signOut() : undefined))} />
      <Text variant="caption" tone="faint" center style={{marginTop: 16}}>Bilyon 2.0</Text>

      <Sheet visible={editing} onClose={() => setEditing(false)} title="Edit profile">
        <TextField label="Display name" value={name} onChangeText={setName} autoCapitalize="words" maxLength={80} />
        <Button title="Save" loading={saving} disabled={!name.trim()} onPress={async () => {
          setSaving(true);
          try {
            await api.updateProfile(name.trim());
            await refresh();
            setEditing(false);
            toast({tone: 'success', title: 'Profile updated'});
          } catch (e) {
            toast({tone: 'danger', title: 'Couldn\'t save', message: errorText(e)});
          } finally {
            setSaving(false);
          }
        }} />
        <View style={{height: 8}} />
        <Text variant="caption" tone="faint" center>Your handle @{session?.user.handle} can't be changed.</Text>
      </Sheet>
      <View style={{height: 1, backgroundColor: t.c.bg}} />
    </Screen>
  );
}
