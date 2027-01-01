/** A friend's battery is dead: they pay a shop on my phone, from their own wallet. I never see their PIN. */
import React, {useState} from 'react';
import {View} from 'react-native';
import type {GuestPayment, MerchantPublic} from '../../api/client';
import {config} from '../../config';
import {AmountKey, pressKey, toMinor} from '../../lib/amountInput';
import {formatMinor} from '../../lib/money';
import type {MainScreenProps} from '../../navigation/types';
import {useApp} from '../../state/AppContext';
import {Avatar, Banner, Button, Row, Screen, Text, TextField} from '../../ui/components';
import {AmountDisplay, Keypad} from '../../ui/Keypad';
import {errorText} from '../errors';
import {SuccessView} from '../pay/SuccessView';
import {GuestFlow} from './GuestFlow';

export function PayHereScreen({navigation}: MainScreenProps<'PayHere'>): React.JSX.Element {
  const {api} = useApp();
  const currency = config.defaultCurrency;
  const [till, setTill] = useState('');
  const [shop, setShop] = useState<MerchantPublic | null>(null);
  const [text, setText] = useState('0');
  const [going, setGoing] = useState(false);
  const [paid, setPaid] = useState<GuestPayment | null>(null);
  const [error, setError] = useState<string | null>(null);
  const minor = toMinor(text, currency);

  if (paid) {
    return (
      <Screen scroll={false}>
        <SuccessView title={`Paid ${paid.merchant.name}`} amount={formatMinor(paid.amount, paid.currency)}
                     subtitle="The person who paid gets an SMS receipt. Nothing about their wallet stays on this phone."
                     onDone={() => navigation.goBack()} />
      </Screen>
    );
  }
  if (going && shop) {
    return <GuestFlow amount={minor} currency={currency} till={shop.short_code} shop={shop.name} onPaid={setPaid}
                      onCancel={() => setGoing(false)} />;
  }
  if (!shop) {
    return (
      <Screen title="Let someone pay here" onBack={() => navigation.goBack()} footer={(
        <Button title="Find the shop" disabled={!/^\d{6}$/.test(till)} onPress={async () => {
          setError(null);
          try {
            setShop(await api.lookupMerchant(till));
          } catch (e) {
            setError(errorText(e));
          }
        }} />
      )}>
        <Text tone="muted" style={{marginBottom: 20}}>
          Somebody next to you can pay a shop from their own wallet with your phone. They need to have switched this on in
          their own app before.
        </Text>
        <TextField label="The shop's till number" value={till} onChangeText={v => setTill(v.replace(/\D/g, '').slice(0, 6))}
                   keyboardType="number-pad" placeholder="6 digits, on the sign" icon="store" autoFocus />
        {error ? <Banner tone="danger" title={error} /> : null}
      </Screen>
    );
  }
  return (
    <Screen title="How much?" onBack={() => setShop(null)} scroll={false} footer={(
      <Button title="Hand over the phone" disabled={minor <= 0 || !shop.verified} onPress={() => setGoing(true)} />
    )}>
      <View style={{flex: 1, justifyContent: 'space-between'}}>
        <View style={{alignItems: 'center', gap: 8}}>
          <Row gap={10}><Avatar name={shop.name} size={34} /><Text variant="subhead">{shop.name}</Text></Row>
          <AmountDisplay value={text} currency={currency} />
          {shop.verified ? null : <Banner tone="warning" title="We haven't checked this shop yet"
                                          message="People can only pay checked shops on somebody else's phone." />}
        </View>
        <Keypad currency={currency} onKey={(k: AmountKey) => setText(v => pressKey(v, k, currency))} />
      </View>
    </Screen>
  );
}
