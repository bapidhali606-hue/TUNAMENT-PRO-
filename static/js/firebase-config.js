// ZX OM FF PREMIUM — Firebase Web App Configuration (tunament-4abb3)
import { initializeApp, getApps } from "https://www.gstatic.com/firebasejs/10.14.1/firebase-app.js";
import {
  getAuth,
  GoogleAuthProvider,
  signInWithEmailAndPassword,
  createUserWithEmailAndPassword,
  signInWithPopup,
  signInWithRedirect,
  getRedirectResult,
  sendEmailVerification,
  sendPasswordResetEmail,
  signOut,
  updateProfile
} from "https://www.gstatic.com/firebasejs/10.14.1/firebase-auth.js";

const firebaseConfig = {
  apiKey: "AIzaSyDtvlCEf6sx_86h_u22DQc5DEEdhO41XRE",
  authDomain: "tunament-4abb3.firebaseapp.com",
  projectId: "tunament-4abb3",
  storageBucket: "tunament-4abb3.firebasestorage.app",
  messagingSenderId: "242709651213",
  appId: "1:242709651213:web:8d0d6f5dbcfd04ca9fda44"
};

export const app = getApps().length ? getApps()[0] : initializeApp(firebaseConfig);
export const auth = getAuth(app);
export const googleProvider = new GoogleAuthProvider();
googleProvider.addScope("email");
googleProvider.setCustomParameters({ prompt: "select_account" });

export {
  signInWithEmailAndPassword,
  createUserWithEmailAndPassword,
  signInWithPopup,
  signInWithRedirect,
  getRedirectResult,
  sendEmailVerification,
  sendPasswordResetEmail,
  signOut,
  updateProfile
};
