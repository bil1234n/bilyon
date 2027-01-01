import React, {useState} from 'react';
import {Pressable, View} from 'react-native';
import {config} from '../../config';
import type {DirectoryEntry} from '../../api/client';
import {AmountKey, pressKey, toMinor} from '../../lib/amountInput';
import {formatMinor} from '../../lib/money';
import type {MainScreenProps} from '../../navigation/types';
import {useApp} from '../../state/AppContext';
import {Avatar, Banner, Button, Row, Screen, Text, TextField} from '../../ui/components';
import {AmountDisplay, Keypad} from '../../ui/Keypad';
import {useTheme} from '../../ui/theme';
import {errorText} from '../errors';
import {RecipientPicker} from './RecipientPicker';
import {SuccessView} from './SuccessView';

/** Ask someone for money; they get it in their inbox (and live, if they're online). */
export function RequestScreen({navigation, route}: MainScreenProps<'Request'>): React.JSX.Element {
  const t = useTheme();
  const {api} = useApp();
  const [from, setFrom] = useState<DirectoryEntry | null>(null);
  const [amount, setAmount] = useState('0');
  const [memo, setMemo] = useState('');
  const [busy, setBusy] = useState(false);
  const [done, setDone] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const ccy = config.defaultCurrency;
  const minor = toMinor(amount, ccy);

  if (done && from) {
    return (
      <Screen scroll={false}>
        <SuccessView title={`Request sent to ${from.display_name}`} amount={formatMinor(minor, ccy)}
                     subtitle="We'll let you know when they pay." onDone={() => navigation.goBack()}
                     secondary={{label: 'View requests', onPress: () => navigation.replace('Requests')}} />
      </Screen>
    );
  }
  if (!from) {
    return (
      <Screen title="Request money" onBack={() => navigation.goBack()}>
        <RecipientPicker initial={route.params?.handle} onPick={setFrom} />
      </Screen>
    );
  }
  return (
    <Screen title="Request" onBack={() => setFrom(null)} scroll={false}
            footer={<Button title={`Request ${formatMinor(minor, ccy)}`} disabled={minor <= 0} loading={busy} onPress={async () => {
              setBusy(true);
              setError(null);
              try {
                await api.createRequest({from_handle: from.handle, amount: minor, currency: ccy, memo});
                setDone(true);
              } catch (e) {
                setError(errorText(e));
              } finally {
                setBusy(false);
              }
            }} />}>
      <View style={{flex: 1, justifyContent: 'space-between'}}>
        <View style={{gap: 8}}>
          <Pressable onPress={() => setFrom(null)} style={{alignSelf: 'center'}}>
            <Row gap={10} style={{backgroundColor: t.c.surface, borderRadius: 999, padding: 6, paddingRight: 14}}>
              <Avatar name={from.display_name} size={30} />
              <Text variant="callout">From {from.display_name}</Text>
            </Row>
          </Pressable>
          <AmountDisplay value={amount} currency={ccy} />
          <TextField placeholder="Add a note (e.g. Dinner on Friday)" value={memo} onChangeText={setMemo} maxLength={140} />
          {error ? <Banner tone="danger" title="Request not sent" message={error} /> : null}
        </View>
        <Keypad currency={ccy} onKey={(k: AmountKey) => setAmount(a => pressKey(a, k, ccy))} />
      </View>
    </Screen>
  );
}
