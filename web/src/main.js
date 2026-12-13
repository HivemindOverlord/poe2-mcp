import { mount } from 'svelte';
import './app.css';
import App from './App.svelte';

// Svelte 5's mount() appends to the target instead of replacing it, so the
// static "Loading calculator..." placeholder from index.html must be removed
// first or it stays above the app as a full-viewport block.
const target = document.getElementById('app');
target.replaceChildren();

const app = mount(App, { target });

export default app;
