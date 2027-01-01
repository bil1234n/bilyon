import React, {useEffect, useState} from 'react';
import {ActivityIndicator, Pressable, ScrollView, View} from 'react-native';
import {ApiError, Counterparty, DirectoryEntry} from '../../api/client';
import {formatPhone, nationalDigits} from '../../auth/deviceStore';
import {useApp} from '../../state/AppContext';
import {Avatar, Card, Chip, ListItem, Pill, Row, Text, TextField} from '../../ui/components';
import {useTheme} from '../../ui/theme';
import {errorText} from '../errors';

const PLATFORMS = [{id: 'bilyon', label: 'Phone or @handle'}, {id: 'x', label: 'X'}, {id: 'instagram', label: 'Instagram'},
  {id: 'tiktok', label: 'TikTok'}] as const;

/** A person with a wallet, or a phone number that doesn't have one yet. */
export type Recipient = DirectoryEntry & {invitePhone?: string};

/** The number typed so far as +251…, or null while it isn't a full Ethiopian mobile number. */
export function asPhone(q: string): string | null {
  if (!/^[+\d][\d\s-]*$/.test(q.trim())) {
    return null;
  }
  const d = nationalDigits(q);
  return /^[79]\d{8}$/.test(d) ? `+251${d}` : null;
}

/** Find who to pay: a phone number, an @handle, a verified social name, or somebody you paid before. */
export function RecipientPicker({onPick, initial, invite}: {onPick(e: Recipient): void; initial?: string;
  /** Offer to send to numbers that don't have Bilyon yet. */ invite?: boolean}): React.JSX.Element {
  const t = useTheme();
  const {api, session, rememberContact} = useApp();
  const [q, setQ] = useState(initial ?? '');
  const [platform, setPlatform] = useState<(typeof PLATFORMS)[number]['id']>('bilyon');
  const [result, setResult] = useState<DirectoryEntry | null>(null);
  const [newPhone, setNewPhone] = useState<string | null>(null);
  const [searching, setSearching] = useState(false);
  const [message, setMessage] = useState<string | null>(null);
  const [recent, setRecent] = useState<Counterparty[]>([]);

  useEffect(() => {
    api.recentContacts().then(r => setRecent(r.items)).catch(() => undefined);
  }, [api]);

  useEffect(() => {
    const phone = platform === 'bilyon' ? asPhone(q) : null;
    const handle = q.trim().replace(/^@/, '');
    setResult(null);
    setNewPhone(null);
    setMessage(null);
    if (!phone && (handle.length < 3 || /^[+\d][\d\s-]*$/.test(handle))) {
      return;
    }
    let live = true;
    const timer = setTimeout(async () => {
      setSearching(true);
      try {
        const found = phone ? (await api.lookupPhone(phone)).person
          : await api.resolve(handle, platform === 'bilyon' ? undefined : platform);
        if (!live) {
          return;
        }
        if (!found) {
          setNewPhone(phone);
        } else if (found.handle === session?.user.handle) {
          setMessage('That\'s you.');
        } else {
          setResult(found);
        }
      } catch (e) {
        if (live) {
          setMessage(e instanceof ApiError && e.status !== 404 ? errorText(e)
            : platform === 'bilyon' ? 'Nobody has that handle.' : 'Nobody on Bilyon has proved that name is theirs.');
        }
      } finally {
        if (live) {
          setSearching(false);
        }
      }
    }, 350);
    return () => {
      live = false;
      clearTimeout(timer);
    };
  }, [q, platform, api, session]);

  async function pick(e: DirectoryEntry): Promise<void> {
    await rememberContact(e.handle, e.user_id);
    onPick(e);
  }

  async function pickRecent(c: Counterparty): Promise<void> {
    try {
      await pick(await api.resolve(c.handle));
    } catch {
      setQ(c.handle);
    }
  }

  return (
    <View>
      <TextField placeholder={platform === 'bilyon' ? '0911 234 567 or @handle' : 'Their name there'} icon="search" value={q}
                 onChangeText={setQ} autoFocus={!initial} accessibilityLabel="Search handle" />
      <ScrollView horizontal showsHorizontalScrollIndicator={false} contentContainerStyle={{gap: 8}}>
        {PLATFORMS.map(p => <Chip key={p.id} label={p.label} active={platform === p.id} onPress={() => setPlatform(p.id)} />)}
      </ScrollView>
      <View style={{marginTop: 16}}>
        {searching ? <ActivityIndicator color={t.c.textMuted} /> : null}
        {result ? (
          <Card padded={false} style={{paddingHorizontal: 16}}>
            <ListItem title={result.display_name} subtitle={`@${result.handle}`} chevron onPress={() => pick(result)}
                      left={<Avatar name={result.display_name} />}
                      right={result.verified ? <Pill label="Checked by ID" tone="success" icon="check" /> : undefined} />
          </Card>
        ) : null}
        {newPhone && !searching ? (
          <Card padded={!invite} style={invite ? {paddingHorizontal: 16} : undefined}>
            {invite ? (
              <ListItem title={formatPhone(newPhone)} subtitle="No Bilyon wallet yet. They'll get an SMS." chevron
                        left={<Avatar name="new" icon="phone" />} onPress={() => onPick({user_id: '', handle: '',
                          display_name: formatPhone(newPhone), device_keys: [], passkeys: [], social: [], invitePhone: newPhone})} />
            ) : <Text variant="callout" tone="muted">{formatPhone(newPhone)} doesn't have a Bilyon wallet yet.</Text>}
          </Card>
        ) : null}
        {message && !searching ? <Text variant="callout" tone="muted" center style={{marginTop: 8}}>{message}</Text> : null}
      </View>
      {!q && recent.length ? (
        <View style={{marginTop: 20}}>
          <Text variant="overline" tone="faint" style={{marginBottom: 12}}>Recent</Text>
          <Row wrap gap={0} style={{rowGap: 18}}>
            {recent.slice(0, 8).map(c => (
              <Pressable key={c.handle} onPress={() => pickRecent(c)} accessibilityRole="button"
                         accessibilityLabel={`Pay ${c.display_name}`} style={{alignItems: 'center', width: '25%', gap: 6}}>
                <Avatar name={c.display_name} size={54} />
                <Text variant="caption" numberOfLines={1}>{c.display_name.split(' ')[0]}</Text>
              </Pressable>
            ))}
          </Row>
        </View>
      ) : null}
      {!q && !recent.length ? (
        <Text variant="callout" tone="muted" style={{marginTop: 24}}>
          Type a phone number. If they don't have Bilyon yet, they get an SMS and the money waits for them for 7 days.
        </Text>
      ) : null}
    </View>
  );
}
