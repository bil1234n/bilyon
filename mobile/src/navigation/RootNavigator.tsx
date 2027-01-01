import {DarkTheme, DefaultTheme, getStateFromPath as defaultGetStateFromPath, LinkingOptions,
  NavigationContainer} from '@react-navigation/native';
import {createBottomTabNavigator} from '@react-navigation/bottom-tabs';
import {createNativeStackNavigator} from '@react-navigation/native-stack';
import React, {useEffect, useRef} from 'react';
import {ActivityIndicator, AppState as RNAppState, Platform, StatusBar, StyleSheet, View} from 'react-native';
import {formatMinor} from '../lib/money';
import {ActivityScreen} from '../screens/ActivityScreen';
import {DevicesScreen} from '../screens/account/DevicesScreen';
import {LimitsScreen} from '../screens/account/LimitsScreen';
import {ProfileScreen} from '../screens/account/ProfileScreen';
import {ChangePinScreen} from '../screens/account/ChangePinScreen';
import {SecurityScreen} from '../screens/account/SecurityScreen';
import {AuthScreen} from '../screens/auth/AuthScreen';
import {CreatePinScreen} from '../screens/auth/CreatePinScreen';
import {OtpScreen} from '../screens/auth/OtpScreen';
import {PhoneScreen} from '../screens/auth/PhoneScreen';
import {PinLoginScreen} from '../screens/auth/PinLoginScreen';
import {ProfileSetupScreen} from '../screens/auth/ProfileSetupScreen';
import {Unlock} from '../screens/auth/Unlock';
import {errorText} from '../screens/errors';
import {BulkPayoutScreen} from '../screens/merchant/BulkPayoutScreen';
import {BusinessCheckScreen} from '../screens/merchant/BusinessCheckScreen';
import {BusinessDeveloperScreen} from '../screens/merchant/BusinessDeveloperScreen';
import {BusinessPaymentScreen} from '../screens/merchant/BusinessPaymentScreen';
import {BusinessScreen} from '../screens/merchant/BusinessScreen';
import {CheckoutScreen} from '../screens/merchant/CheckoutScreen';
import {PayMerchantScreen} from '../screens/merchant/PayMerchantScreen';
import {PayHereScreen} from '../screens/merchant/PayHereScreen';
import {ReceiptScreen} from '../screens/merchant/ReceiptScreen';
import {SaleScreen} from '../screens/merchant/SaleScreen';
import {GuestPayScreen} from '../screens/account/GuestPayScreen';
import {InvoiceScreen, PayLinkScreen, SubscribeScreen, SubscriptionsScreen} from '../screens/merchant/BillingScreens';
import {ClaimScreen, ScanScreen} from '../screens/pay/ScanScreen';
import {AddMoneyScreen} from '../screens/pay/AddMoneyScreen';
import {AgentScreen, CashOutScreen} from '../screens/pay/CashScreens';
import {ToBankScreen} from '../screens/pay/ToBankScreen';
import {BusinessPaymentsScreen, DisputeDetailScreen, NewDisputeScreen} from '../screens/account/DisputeScreens';
import {parseScan} from '../lib/scan';
import {NotificationsScreen, StatementsScreen, VerificationScreen} from '../screens/account/AccountExtrasScreens';
import {BillPayScreen, BillReceiptScreen} from '../screens/bills/BillPayScreen';
import {BillsScreen} from '../screens/bills/BillsScreen';
import {CatchScreen, IncomingThrows} from '../screens/flick/CatchScreen';
import {FlickScreen} from '../screens/flick/FlickScreen';
import {HomeScreen} from '../screens/HomeScreen';
import {MiniAppsScreen} from '../screens/MiniAppsScreen';
import {OfflineScreen} from '../screens/OfflineScreen';
import {ConvertScreen} from '../screens/pay/ConvertScreen';
import {ReceiveScreen} from '../screens/pay/ReceiveScreen';
import {RequestScreen} from '../screens/pay/RequestScreen';
import {RequestsScreen} from '../screens/pay/RequestsScreen';
import {SendScreen} from '../screens/pay/SendScreen';
import {SimulatorScreen} from '../screens/SimulatorScreen';
import {SplitScreen} from '../screens/split/SplitScreen';
import {TouchScreen} from '../screens/touch/TouchScreen';
import {WebLoginScreen} from '../screens/account/WebLoginScreen';
import {TransactionDetailScreen} from '../screens/TransactionDetailScreen';
import {useApp} from '../state/AppContext';
import {ConfirmProvider} from '../state/ConfirmContext';
import {useTheme} from '../ui/theme';
import {useToast} from '../ui/Toast';
import {navigationRef} from './ref';
import {TabBar} from './TabBar';
import type {AuthStackParams, MainStackParams, TabParams} from './types';

const Auth = createNativeStackNavigator<AuthStackParams>();
const Main = createNativeStackNavigator<MainStackParams>();
const Tabs = createBottomTabNavigator<TabParams>();
const LOCK_AFTER_MS = 60_000;

/** bilyon:// deep links: checkouts, tills, payment links, invoices, plans, disputes, and claim links (whose secret
 * lives in the #fragment, which the default path parser drops, so those go through `parseScan`). */
const linking: LinkingOptions<MainStackParams> = {
  prefixes: ['bilyon://'],
  config: {screens: {Checkout: 'checkout/:id', PayMerchant: 'pay/merchant/:shortCode', PayLink: 'link/:slug',
    Invoice: 'invoice/:id', Subscribe: 'subscribe/:planId', DisputeDetail: 'dispute/:id', WebLogin: 'web-login/:id'}},
  getStateFromPath: (path, options) => {
    const target = parseScan(`bilyon://${path.replace(/^\//, '')}`);
    if (target?.screen === 'Claim') {
      return {routes: [{name: 'Tabs'}, {name: 'Claim', params: target.params}]} as never;
    }
    return defaultGetStateFromPath(path, options);
  },
};

function MainTabs(): React.JSX.Element {
  return (
    <Tabs.Navigator tabBar={p => <TabBar {...p} />} screenOptions={{headerShown: false}}>
      <Tabs.Screen name="Home" component={HomeScreen} />
      <Tabs.Screen name="Activity" component={ActivityScreen} />
      <Tabs.Screen name="Pay" component={TouchScreen as never} />
      <Tabs.Screen name="Offline" component={OfflineScreen as never} />
      <Tabs.Screen name="Profile" component={ProfileScreen} />
    </Tabs.Navigator>
  );
}

/** Global toasts for things that happen while you're elsewhere in the app. */
function LiveNotifications(): null {
  const {onEvent} = useApp();
  const toast = useToast();
  useEffect(() => onEvent(e => {
    const d = e.data;
    if (e.event === 'transaction.posted' && Number(d.amount) > 0 && d.account_kind === 'USER_WALLET' &&
        d.kind !== 'DEPOSIT' && d.kind !== 'FX_EXCHANGE' && d.kind !== 'TOP_UP' && d.kind !== 'BANK_TRANSFER_RETURNED' &&
        !(navigationRef.isReady() && navigationRef.getCurrentRoute()?.name === 'Catch')) { // that screen says so itself
      toast({tone: 'success', title: `You received ${formatMinor(Number(d.amount), String(d.currency))}`});
    } else if (e.event === 'wallet.topped_up' && navigationRef.isReady() && navigationRef.getCurrentRoute()?.name !== 'AddMoney') {
      toast({tone: 'success', title: `${formatMinor(Number(d.amount), String(d.currency))} arrived from ${String(d.method_name)}`});
    } else if (e.event === 'bank_transfer.paid') {
      toast({tone: 'success', title: `${String(d.name)} got ${formatMinor(Number(d.amount), String(d.currency))}`, message: String(d.bank)});
    } else if (e.event === 'bank_transfer.returned') {
      toast({tone: 'danger', title: `${String(d.bank)} sent ${formatMinor(Number(d.amount), String(d.currency))} back`,
        message: 'It\'s in your wallet again, fee included.'});
    } else if (e.event === 'request.received') {
      toast({tone: 'info', title: `${String(d.name ?? d.from)} asked you for ${formatMinor(Number(d.amount), String(d.currency))}`,
        message: d.memo ? String(d.memo) : undefined});
    } else if (e.event === 'request.updated' && d.status === 'PAID') {
      toast({tone: 'success', title: 'Your request was paid'});
    } else if (e.event === 'payment.prompt' && navigationRef.isReady()) {
      // Push-to-pay: a merchant sent a payment to this phone. Open it straight away, like a USSD push.
      navigationRef.navigate('Checkout', {id: String(d.payment_id)});
    }
  }), [onEvent, toast]);
  return null;
}

/**
 * App lock: opening the app, or coming back after a minute, asks for fingerprint / face or the PIN before anything is
 * shown. What you were doing stays open underneath. Screenshots and the app-switcher preview are blocked meanwhile.
 */
function AppLock({cold}: {cold?: boolean}): React.JSX.Element | null {
  const {pinDevice, session, locked, lock, signOut, hardware, api} = useApp();
  const toast = useToast();
  const hiddenAt = useRef<number | null>(null);
  const mine = !!session && pinDevice?.user_id === session.user.id;

  useEffect(() => {
    const sub = RNAppState.addEventListener('change', st => {
      if (st === 'background') {
        hiddenAt.current = Date.now();
      } else if (st === 'active' && hiddenAt.current) {
        if (mine && Date.now() - hiddenAt.current > LOCK_AFTER_MS) {
          lock();
        }
        hiddenAt.current = null;
      }
    });
    return () => sub.remove();
  }, [lock, mine]);
  useEffect(() => hardware.guard.protectScreen(locked), [hardware, locked]);

  if (!locked || !mine) {
    return null;
  }
  return (
    <View style={cold ? {flex: 1} : StyleSheet.absoluteFill}>
      <Unlock testID="app-lock" onSwitch={() => void signOut()} onForgotten={() => undefined}
              onForgot={() => {
                // A new PIN needs the SMS steps, which live before sign-in.
                void signOut().then(() => api.phoneStart(pinDevice.phone, 'reset_pin'))
                  .then(otp => authRef.current?.navigate('Otp', {otp, purpose: 'reset_pin'}))
                  .catch(e => toast({tone: 'danger', title: errorText(e)}));
              }} />
    </View>
  );
}

/** Set while the sign-in screens are showing. */
const authRef: {current: {navigate(name: 'Otp', params: AuthStackParams['Otp']): void} | null} = {current: null};

export function RootNavigator(): React.JSX.Element {
  const t = useTheme();
  const {ready, session, pinDevice, locked} = useApp();
  // Nothing private is even loaded until the first unlock.
  const opened = useRef(false);
  if (session && !locked) {
    opened.current = true;
  } else if (!session) {
    opened.current = false;
  }
  const navTheme = {
    ...(t.dark ? DarkTheme : DefaultTheme),
    colors: {...(t.dark ? DarkTheme : DefaultTheme).colors, background: t.c.bg, card: t.c.surface, primary: t.c.primary,
      border: t.c.border, text: t.c.text},
  };
  if (!ready) {
    return (
      <View style={{flex: 1, backgroundColor: t.c.bg, alignItems: 'center', justifyContent: 'center'}}>
        <ActivityIndicator color={t.c.primary} />
      </View>
    );
  }
  return (
    <NavigationContainer theme={navTheme} ref={navigationRef} linking={session && Platform.OS !== 'web' ? linking : undefined}>
      <StatusBar barStyle={t.dark ? 'light-content' : 'dark-content'} backgroundColor={t.c.bg} />
      {session && !opened.current ? <AppLock cold /> : session ? (
        <ConfirmProvider>
          <LiveNotifications />
          <IncomingThrows />
          <Main.Navigator screenOptions={{headerShown: false, animation: 'slide_from_right',
            contentStyle: {backgroundColor: t.c.bg}}}>
            <Main.Screen name="Tabs" component={MainTabs} />
            <Main.Screen name="Send" component={SendScreen} />
            <Main.Screen name="Request" component={RequestScreen} />
            <Main.Screen name="Receive" component={ReceiveScreen} />
            <Main.Screen name="Requests" component={RequestsScreen} />
            <Main.Screen name="TransactionDetail" component={TransactionDetailScreen} />
            <Main.Screen name="Convert" component={ConvertScreen} />
            <Main.Screen name="Split" component={SplitScreen} />
            <Main.Screen name="MiniApps" component={MiniAppsScreen} />
            <Main.Screen name="Security" component={SecurityScreen} />
            <Main.Screen name="Devices" component={DevicesScreen} />
            <Main.Screen name="Limits" component={LimitsScreen} />
            <Main.Screen name="Simulator" component={SimulatorScreen} />
            <Main.Screen name="ChangePin" component={ChangePinScreen} />
            <Main.Screen name="Touch" component={TouchScreen as never} options={{animation: 'slide_from_bottom'}} />
            <Main.Screen name="Flick" component={FlickScreen} />
            <Main.Screen name="Catch" component={CatchScreen} options={{animation: 'slide_from_bottom'}} />
            <Main.Screen name="WebLogin" component={WebLoginScreen} options={{presentation: 'modal'}} />
            <Main.Screen name="PayMerchant" component={PayMerchantScreen} />
            <Main.Screen name="Checkout" component={CheckoutScreen} options={{presentation: 'modal',
              animation: 'slide_from_bottom'}} />
            <Main.Screen name="Receipt" component={ReceiptScreen} options={{gestureEnabled: false,
              animation: 'fade'}} />
            <Main.Screen name="Business" component={BusinessScreen} />
            <Main.Screen name="Sale" component={SaleScreen} />
            <Main.Screen name="PayHere" component={PayHereScreen} />
            <Main.Screen name="GuestPay" component={GuestPayScreen} />
            <Main.Screen name="BusinessDeveloper" component={BusinessDeveloperScreen} />
            <Main.Screen name="BusinessCheck" component={BusinessCheckScreen} />
            <Main.Screen name="BulkPayout" component={BulkPayoutScreen} />
            <Main.Screen name="BusinessPayment" component={BusinessPaymentScreen} />
            <Main.Screen name="Bills" component={BillsScreen} />
            <Main.Screen name="BillPay" component={BillPayScreen} />
            <Main.Screen name="BillReceipt" component={BillReceiptScreen} options={{gestureEnabled: false, animation: 'fade'}} />
            <Main.Screen name="Notifications" component={NotificationsScreen} />
            <Main.Screen name="Verification" component={VerificationScreen} />
            <Main.Screen name="Statements" component={StatementsScreen} />
            <Main.Screen name="Subscriptions" component={SubscriptionsScreen} />
            <Main.Screen name="Subscribe" component={SubscribeScreen} options={{presentation: 'modal'}} />
            <Main.Screen name="PayLink" component={PayLinkScreen} options={{presentation: 'modal'}} />
            <Main.Screen name="Invoice" component={InvoiceScreen} options={{presentation: 'modal'}} />
            <Main.Screen name="Scan" component={ScanScreen} options={{animation: 'fade'}} />
            <Main.Screen name="CashOut" component={CashOutScreen} />
            <Main.Screen name="AddMoney" component={AddMoneyScreen} />
            <Main.Screen name="ToBank" component={ToBankScreen} />
            <Main.Screen name="Agent" component={AgentScreen} />
            <Main.Screen name="Claim" component={ClaimScreen} options={{presentation: 'modal'}} />
            <Main.Screen name="BusinessPayments" component={BusinessPaymentsScreen} />
            <Main.Screen name="NewDispute" component={NewDisputeScreen} />
            <Main.Screen name="DisputeDetail" component={DisputeDetailScreen} />
          </Main.Navigator>
          <AppLock />
        </ConfirmProvider>
      ) : (
        <Auth.Navigator screenListeners={({navigation: n}) => {
          authRef.current = n as never;
          return {};
        }} initialRouteName={pinDevice ? 'PinLogin' : 'Phone'}
                        screenOptions={{headerShown: false, animation: 'slide_from_right',
                          contentStyle: {backgroundColor: t.c.bg}}}>
          <Auth.Screen name="PinLogin" component={PinLoginScreen} initialParams={{mode: 'login'}} />
          <Auth.Screen name="Phone" component={PhoneScreen} />
          <Auth.Screen name="Otp" component={OtpScreen} />
          <Auth.Screen name="ProfileSetup" component={ProfileSetupScreen} />
          <Auth.Screen name="CreatePin" component={CreatePinScreen} />
          <Auth.Screen name="Auth" component={AuthScreen} />
        </Auth.Navigator>
      )}
    </NavigationContainer>
  );
}
